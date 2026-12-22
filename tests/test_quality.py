"""Synthetic quality metrics, policy boundaries and scanner integration."""

import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageFilter
from pydantic import ValidationError

from visionaudit import QualityConfig, QualityScanResult, scan_dataset
from visionaudit.models import FileStatus, ScanResult
from visionaudit.quality import analyze_quality, assess_quality, measure_quality
from visionaudit.quality_models import QualityIssueCode, QualityMeasurements


def issue_codes(result):
    return {issue.code for issue in result.issues}


def flat(path: Path, level: int, size=(80, 80), mode="L"):
    with Image.new(mode, size, level) as image:
        image.save(path)


def checkerboard(size=128, block=8):
    y, x = np.indices((size, size))
    return Image.fromarray((((x // block + y // block) % 2) * 255).astype(np.uint8))


def test_laplacian_matches_reference_and_intensity_statistics():
    with Image.fromarray(np.array([[0, 255], [255, 0]], dtype=np.uint8)) as image:
        values = measure_quality(image)
        reference = cv2.Laplacian(np.asarray(image), cv2.CV_64F).var()
    assert values.blur_variance == pytest.approx(reference)
    assert values.brightness_mean == pytest.approx(127.5)
    assert values.contrast_stddev == pytest.approx(127.5)
    assert values.pixel_count == 4
    assert values.aspect_ratio == 1.0


def test_blur_relative_not_absolute():
    with checkerboard() as sharp, sharp.filter(ImageFilter.GaussianBlur(3)) as blurred:
        sharp_values = measure_quality(sharp)
        blurred_values = measure_quality(blurred)
    assert sharp_values.blur_variance > blurred_values.blur_variance
    policy = QualityConfig(
        blur_threshold=(sharp_values.blur_variance + blurred_values.blur_variance) / 2
    )
    assert QualityIssueCode.POTENTIAL_BLUR not in {
        i.code for i in assess_quality(sharp_values, policy)
    }
    assert QualityIssueCode.POTENTIAL_BLUR in {
        i.code for i in assess_quality(blurred_values, policy)
    }


@pytest.mark.parametrize(
    ("level", "expected"),
    [(10, QualityIssueCode.DARK_IMAGE), (250, QualityIssueCode.BRIGHT_IMAGE)],
)
def test_dark_bright_and_low_contrast(level, expected):
    with Image.new("L", (80, 80), level) as image:
        result = analyze_quality(image, "flat.png", QualityConfig())
    assert result.measurements is not None
    assert result.measurements.brightness_mean == pytest.approx(level)
    assert result.measurements.contrast_stddev == 0.0
    assert expected in issue_codes(result)
    assert QualityIssueCode.LOW_CONTRAST in issue_codes(result)


def test_high_contrast():
    with checkerboard() as image:
        result = analyze_quality(image, "checker.png", QualityConfig())
    assert result.measurements is not None
    assert result.measurements.contrast_stddev == pytest.approx(127.5)
    assert QualityIssueCode.LOW_CONTRAST not in issue_codes(result)


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((32, 128), {QualityIssueCode.WIDTH_BELOW_MIN}),
        ((128, 32), {QualityIssueCode.HEIGHT_BELOW_MIN}),
        ((64, 64), set()),
        ((160, 80), set()),
        ((80, 160), set()),
    ],
)
def test_resolution_portrait_landscape(size, expected):
    with Image.new("L", size, 128) as image:
        result = analyze_quality(image, "rect.png", QualityConfig())
    assert result.measurements is not None
    assert result.measurements.pixel_count == size[0] * size[1]
    assert result.measurements.aspect_ratio == pytest.approx(size[0] / size[1])
    assert (
        issue_codes(result) & {QualityIssueCode.WIDTH_BELOW_MIN, QualityIssueCode.HEIGHT_BELOW_MIN}
        == expected
    )
    assert not issue_codes(result) & {
        QualityIssueCode.ASPECT_RATIO_ABOVE_MAX,
        QualityIssueCode.ASPECT_RATIO_BELOW_MIN,
    }


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((40, 160), QualityIssueCode.ASPECT_RATIO_BELOW_MIN),
        ((160, 40), QualityIssueCode.ASPECT_RATIO_ABOVE_MAX),
        ((80, 160), None),
        ((160, 80), None),
    ],
)
def test_aspect_ratio_is_opt_in(size, expected):
    policy = QualityConfig(min_aspect_ratio=0.5, max_aspect_ratio=2.0)
    with Image.new("L", size, 128) as image:
        result = analyze_quality(image, "rect.png", policy)
    actual = issue_codes(result) & {
        QualityIssueCode.ASPECT_RATIO_ABOVE_MAX,
        QualityIssueCode.ASPECT_RATIO_BELOW_MIN,
    }
    assert actual == ({expected} if expected else set())


@pytest.mark.parametrize("brightness", [40.0, 215.0])
def test_boundary_equality_not_flagged(brightness):
    metrics = QualityMeasurements(
        width=64, height=64, brightness_mean=brightness, contrast_stddev=20.0, blur_variance=100.0
    )
    assert assess_quality(metrics, QualityConfig(min_aspect_ratio=1.0, max_aspect_ratio=1.0)) == ()


@pytest.mark.parametrize(
    "bad",
    [
        {"blur_threshold": -1},
        {"blur_threshold": float("nan")},
        {"contrast_threshold": float("inf")},
        {"contrast_threshold": 128},
        {"dark_threshold": -1},
        {"bright_threshold": 256},
        {"dark_threshold": 220},
        {"dark_threshold": 215},
        {"min_width": 0},
        {"min_height": -1},
        {"min_width": 1.5},
        {"min_width": True},
        {"blur_threshold": True},
        {"min_aspect_ratio": 0},
        {"max_aspect_ratio": -1},
        {"min_aspect_ratio": 2, "max_aspect_ratio": 1},
        {"max_aspect_ratio": float("inf")},
        {"typo": 1},
    ],
)
def test_invalid_config(bad):
    with pytest.raises(ValidationError):
        QualityConfig.model_validate(bad)


@pytest.mark.parametrize("mode,color", [("L", 120), ("RGB", (120, 120, 120))])
def test_grayscale_and_rgb(mode, color):
    with Image.new(mode, (65, 70), color) as image:
        assert measure_quality(image).brightness_mean == pytest.approx(120)


def test_transparency_neutral_background():
    with (
        Image.new("RGBA", (80, 80), (255, 0, 0, 0)) as hidden_red,
        Image.new("RGBA", (80, 80), (0, 0, 255, 0)) as hidden_blue,
        Image.new("RGBA", (80, 80), (0, 0, 0, 128)) as partial_black,
        Image.new("P", (80, 80)) as palette,
    ):
        palette.info["transparency"] = 0
        assert measure_quality(hidden_red).brightness_mean == 128
        assert measure_quality(hidden_blue).brightness_mean == 128
        assert measure_quality(partial_black).brightness_mean == pytest.approx(64, abs=1)
        assert measure_quality(palette).brightness_mean == 128


def test_small_single_pixel_image_is_measurable():
    with Image.new("L", (1, 1), 150) as image:
        result = analyze_quality(image, "tiny.png", QualityConfig())
    assert result.status == "analyzed"
    assert result.measurements.blur_variance == 0
    assert QualityIssueCode.WIDTH_BELOW_MIN in issue_codes(result)
    assert QualityIssueCode.HEIGHT_BELOW_MIN in issue_codes(result)


def test_scanner_json_compatibility_and_skipped_candidates(tmp_path):
    flat(tmp_path / "ok.png", 128)
    flat(tmp_path / "dark.png", 10)
    flat(tmp_path / "over-limit.png", 128, size=(100, 100))
    (tmp_path / "bad.jpg").write_bytes(b"corrupt")
    (tmp_path / "labels.txt").write_text("class")
    normal = scan_dataset(tmp_path, max_pixels=6400)
    opt_in = scan_dataset(tmp_path, max_pixels=6400, quality=QualityConfig())
    assert type(normal) is ScanResult
    assert isinstance(opt_in, QualityScanResult)
    base_json = json.loads(normal.model_dump_json())
    quality_json = json.loads(opt_in.model_dump_json())
    assert set(base_json) == {"records", "summary", "discovery_issues"}
    assert {key: quality_json[key] for key in base_json} == base_json
    assert set(quality_json) - set(base_json) == {
        "quality_config",
        "quality_records",
        "quality_summary",
    }
    summary = opt_in.quality_summary
    assert (summary.analyzed, summary.failed, summary.not_analyzed) == (2, 0, 2)
    assert summary.images_with_warnings == 2
    assert summary.issue_counts[QualityIssueCode.DARK_IMAGE] == 1
    assert QualityScanResult.model_validate_json(opt_in.model_dump_json()) == opt_in


def test_metadata_mode_does_not_import_opencv(tmp_path):
    flat(tmp_path / "ok.png", 128)
    code = (
        "import sys; from visionaudit import scan_dataset; "
        "scan_dataset(sys.argv[1]); assert 'cv2' not in sys.modules "
        "and 'visionaudit.quality' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True)


def test_quality_does_not_reopen_image_or_modify_files(tmp_path, monkeypatch):
    flat(tmp_path / "ok.png", 128)
    before = (tmp_path / "ok.png").read_bytes()
    original = Image.open
    handles = []

    def track(source, *args, **kwargs):
        handles.append(source)
        return original(source, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track)
    result = scan_dataset(tmp_path, quality=QualityConfig())
    assert result.quality_summary.analyzed == 1
    assert len(handles) == 2
    assert handles[0] is handles[1] and handles[0].closed
    assert (tmp_path / "ok.png").read_bytes() == before


def test_quality_failure_keeps_readability_distinct(tmp_path, monkeypatch):
    from visionaudit import quality

    flat(tmp_path / "ok.png", 128)

    def fail(image):
        raise cv2.error("synthetic decoder error")

    monkeypatch.setattr(quality, "measure_quality", fail)
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.records[0].status == FileStatus.READABLE
    assert report.quality_records[0].status == "failed"
    assert report.quality_records[0].error == "analysis_failed"
    assert report.quality_summary.failed == 1
    assert report.quality_summary.analyzed == 0


def test_empty_quality_report(tmp_path):
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.quality_summary.analyzed == 0
    assert report.quality_summary.failed == 0
    assert report.quality_summary.not_analyzed == 0
    assert report.quality_summary.issue_counts == {}


def test_quality_not_attempted_on_file_size_limit_or_permission_error(tmp_path, monkeypatch):
    from visionaudit import quality

    flat(tmp_path / "large.png", 128)
    flat(tmp_path / "blocked.png", 128)
    original_open = Image.open

    def denied(source, *args, **kwargs):
        if Path(source.name).name == "blocked.png":
            raise PermissionError("synthetic permission error")
        return original_open(source, *args, **kwargs)

    def should_not_analyze(*args, **kwargs):
        pytest.fail("Uninspected images must not receive quality measurements")

    monkeypatch.setattr(Image, "open", denied)
    monkeypatch.setattr(quality, "analyze_quality", should_not_analyze)
    (tmp_path / "large.png").write_bytes(b"x" * 10000)
    report = scan_dataset(tmp_path, max_file_bytes=1000, quality=QualityConfig())
    assert report.summary.unreadable == 1
    assert report.summary.skipped == 1
    assert report.quality_summary.not_analyzed == 2
    assert not report.quality_records


def test_quality_resource_failure_stays_distinct(tmp_path, monkeypatch):
    from visionaudit import quality

    flat(tmp_path / "ok.png", 128)

    def fail(image):
        raise MemoryError("synthetic memory pressure")

    monkeypatch.setattr(quality, "measure_quality", fail)
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.records[0].readable is True
    assert report.quality_records[0].error == "resource_limit"
    assert report.quality_summary.failed == 1


def test_quality_measurement_discarded_for_changed_file(tmp_path, monkeypatch):
    from visionaudit import quality

    path = tmp_path / "candidate.png"
    flat(path, 128)
    original = quality.analyze_quality

    def changed(image, relative_path, config):
        result = original(image, relative_path, config)
        flat(path, 42, size=(81, 80))
        return result

    monkeypatch.setattr(quality, "analyze_quality", changed)
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.records[0].status == FileStatus.SKIPPED
    assert not report.quality_records
    assert report.quality_summary.not_analyzed == 1


@pytest.mark.parametrize(
    "fmt,extension", [("JPEG", "jpg"), ("PNG", "png"), ("TIFF", "tiff"), ("WEBP", "webp")]
)
@pytest.mark.parametrize("orientation", range(1, 9))
def test_exif_display_geometry_and_step1_metadata(tmp_path, fmt, extension, orientation):
    from PIL import ImageOps

    path = tmp_path / f"oriented.{extension}"
    exif = Image.Exif()
    exif[274] = orientation
    with Image.new("RGB", (40, 80), (200, 100, 20)) as image:
        image.save(path, format=fmt, exif=exif)
    before = path.read_bytes()
    with Image.open(path) as loaded:
        loaded.load()
        with ImageOps.exif_transpose(loaded) as displayed:
            expected = displayed.size
    assert expected == ((80, 40) if orientation in (5, 6, 7, 8) else (40, 80))
    base = scan_dataset(tmp_path)
    quality = scan_dataset(tmp_path, quality=QualityConfig(min_width=60, min_height=30))
    assert quality.records == base.records
    measured = quality.quality_records[0].measurements
    assert measured is not None
    assert (measured.width, measured.height) == expected
    assert measured.pixel_count == 3200
    assert (QualityIssueCode.WIDTH_BELOW_MIN in issue_codes(quality.quality_records[0])) == (
        expected[0] < 60
    )
    assert path.read_bytes() == before


def test_orientation_does_not_require_a_second_decode_or_pixel_rotation():
    with checkerboard(128) as original:
        exif = original.getexif()
        exif[274] = 6
        oriented = measure_quality(original)
        with original.transpose(Image.Transpose.ROTATE_270) as rotated:
            rotated.getexif().clear()
            actual = measure_quality(rotated)
    assert oriented.blur_variance == pytest.approx(actual.blur_variance)
    assert oriented.brightness_mean == pytest.approx(actual.brightness_mean)
    assert oriented.contrast_stddev == pytest.approx(actual.contrast_stddev)


@pytest.mark.parametrize(
    "mode,color,expected",
    [
        ("1", 1, 255.0),
        ("CMYK", (0, 255, 255, 0), 76.0),
        ("I;16", 65535, 255.0),
        ("I", -100, 0.0),
        ("F", 123.0, 123.0),
        ("LA", (0, 0), 128.0),
    ],
)
def test_unusual_finite_modes(mode, color, expected):
    with Image.new(mode, (80, 80), color) as image:
        assert measure_quality(image).brightness_mean == pytest.approx(expected)


def test_premultiplied_alpha_matches_straight_alpha():
    with Image.new("RGBa", (80, 80), (64, 32, 0, 128)) as premultiplied:
        with premultiplied.convert("RGBA") as straight:
            assert measure_quality(premultiplied) == measure_quality(straight)


@pytest.mark.parametrize("nonfinite", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_float_tiff_is_readable_but_not_measured(tmp_path, nonfinite):
    pixels = np.full((80, 80), 50, np.float32)
    pixels[7, 9] = nonfinite
    with Image.fromarray(pixels) as image:
        image.save(tmp_path / "float.tiff")
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.records[0].status == FileStatus.READABLE
    assert report.quality_records[0].error == "nonfinite_pixels"
    assert report.quality_summary.failed == 1


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("position", ["mean", "contrast", "laplacian"])
def test_nonfinite_backend_statistics_cannot_be_clamped_to_valid_numbers(
    monkeypatch, value, position
):
    original = cv2.meanStdDev
    calls = 0

    def bad_stats(array):
        nonlocal calls
        calls += 1
        mean, deviation = original(array)
        if position == "mean" and calls == 1:
            mean[0, 0] = value
        elif position == "contrast" and calls == 1:
            deviation[0, 0] = value
        elif position == "laplacian" and calls == 2:
            deviation[0, 0] = value
        return mean, deviation

    monkeypatch.setattr(cv2, "meanStdDev", bad_stats)
    with Image.new("L", (80, 80), 128) as image:
        result = analyze_quality(image, "bad.png", QualityConfig())
    assert result.status == "failed"
    assert result.measurements is None


@pytest.mark.parametrize("exception", [IndexError, RuntimeError, TypeError])
def test_unusual_quality_exception_cannot_change_integrity(tmp_path, monkeypatch, exception):
    from visionaudit import quality

    flat(tmp_path / "one.png", 128)
    flat(tmp_path / "two.png", 128)
    original = quality.measure_quality
    calls = 0

    def fail_one(image):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise exception("synthetic codec error")
        return original(image)

    monkeypatch.setattr(quality, "measure_quality", fail_one)
    report = scan_dataset(tmp_path, quality=QualityConfig())
    assert report.summary.readable == 2
    assert report.quality_summary.failed == 1
    assert report.quality_summary.analyzed == 1


def test_grayscale_fast_path_does_not_copy_or_close_original(monkeypatch):
    original = Image.Image.convert

    def fail_for_l(image, *args, **kwargs):
        if image.mode == "L":
            pytest.fail("Existing L plane should be borrowed")
        return original(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "convert", fail_for_l)
    with Image.new("L", (80, 80), 40) as image:
        assert measure_quality(image).brightness_mean == 40
        assert image.getpixel((0, 0)) == 40


def test_missing_or_invalid_exif_falls_back_to_decoder_geometry(monkeypatch):
    with Image.new("RGB", (40, 80), "green") as image:
        image.getexif()[274] = 100
        measured = measure_quality(image)
        assert measured.exif_orientation is None
        assert (measured.width, measured.height) == (40, 80)

        def malformed():
            raise ValueError("synthetic malformed EXIF")

        monkeypatch.setattr(image, "getexif", malformed)
        measured = measure_quality(image)
        assert measured.exif_orientation is None
        assert (measured.width, measured.height) == (40, 80)


def test_original_default_safety_limits_preserved():
    from visionaudit.scanner import DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_PIXELS

    assert DEFAULT_MAX_FILE_BYTES == 64 * 1024 * 1024
    assert DEFAULT_MAX_PIXELS == 25_000_000
