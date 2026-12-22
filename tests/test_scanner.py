"""Synthetic datasets exercise scanner behavior without real user data."""

import os
import struct
from pathlib import Path

import pytest
from PIL import Image

from visionaudit import scan_dataset
from visionaudit.models import FileStatus, RecordReason


def make_image(path: Path, fmt: str, size: tuple[int, int] = (12, 8)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.new("RGB", size, "red") as image:
        image.save(path, format=fmt)


@pytest.mark.parametrize(
    ("suffix", "fmt"),
    [
        (".jpg", "JPEG"),
        (".JPEG", "JPEG"),
        (".png", "PNG"),
        (".bmp", "BMP"),
        (".tif", "TIFF"),
        (".tiff", "TIFF"),
        (".webp", "WEBP"),
        (".gif", "GIF"),
    ],
)
def test_supported_formats(tmp_path, suffix, fmt):
    make_image(tmp_path / "nested" / f"test{suffix}", fmt)
    result = scan_dataset(tmp_path)
    (record,) = result.records
    assert record.relative_path == f"nested/test{suffix}"
    assert record.extension == suffix.lower()
    assert record.format == fmt
    assert (record.width, record.height) == (12, 8)
    assert record.size_bytes == (tmp_path / "nested" / f"test{suffix}").stat().st_size
    assert record.status == FileStatus.READABLE
    assert record.readable is True
    assert result.summary.readable == 1


def test_deterministic_nested_discovery_and_mixed_files(tmp_path):
    make_image(tmp_path / "b" / "z.png", "PNG")
    make_image(tmp_path / "a" / "a.jpg", "JPEG")
    (tmp_path / "labels.txt").write_text("class 0")
    (tmp_path / "bad.jpg").write_bytes(b"not an image")
    result = scan_dataset(tmp_path)
    assert [record.relative_path for record in result.records] == [
        "bad.jpg",
        "labels.txt",
        "a/a.jpg",
        "b/z.png",
    ]
    assert result.summary.model_dump() == {
        "total_files": 4,
        "image_candidates": 3,
        "readable": 2,
        "unreadable": 1,
        "unsupported": 1,
        "skipped": 0,
        "discovery_issues": 0,
    }
    bad, unsupported, *_ = result.records
    assert bad.reason == RecordReason.DECODE_FAILED
    assert bad.readable is False
    assert unsupported.reason == RecordReason.UNSUPPORTED_EXTENSION
    assert unsupported.readable is None


def test_actual_format_not_suffix(tmp_path):
    make_image(tmp_path / "renamed.jpg", "PNG")
    record = scan_dataset(tmp_path).records[0]
    assert record.format == "PNG"
    assert record.status == FileStatus.READABLE


def test_unsupported_detected_format(tmp_path):
    make_image(tmp_path / "renamed.png", "PPM")
    record = scan_dataset(tmp_path).records[0]
    assert record.format == "PPM"
    assert record.status == FileStatus.UNSUPPORTED
    assert record.reason == RecordReason.UNSUPPORTED_FORMAT


def test_empty_candidate_is_unreadable(tmp_path):
    (tmp_path / "empty.png").touch()
    assert scan_dataset(tmp_path).records[0].status == FileStatus.UNREADABLE


def test_truncated_jpeg_not_readable(tmp_path):
    path = tmp_path / "bad.jpg"
    make_image(path, "JPEG", (32, 32))
    data = path.read_bytes()
    path.write_bytes(data[:-30])
    record = scan_dataset(tmp_path).records[0]
    assert record.status == FileStatus.UNREADABLE


def test_corrupt_png_crc(tmp_path):
    path = tmp_path / "bad.png"
    make_image(path, "PNG")
    data = bytearray(path.read_bytes())
    offset = data.index(b"IDAT")
    length = struct.unpack(">I", data[offset - 4 : offset])[0]
    data[offset + 4 + length] ^= 0xFF  # Damage the IDAT CRC, not the decoded pixels.
    path.write_bytes(data)
    assert scan_dataset(tmp_path).records[0].status == FileStatus.UNREADABLE


def test_pixel_limit_preserves_dimensions(tmp_path):
    make_image(tmp_path / "big.png", "PNG", (20, 20))
    record = scan_dataset(tmp_path, max_pixels=100).records[0]
    assert record.status == FileStatus.SKIPPED
    assert record.reason == RecordReason.PIXEL_LIMIT
    assert record.readable is None
    assert (record.width, record.height) == (20, 20)


def test_pillow_bomb_limit_respected(tmp_path, monkeypatch):
    make_image(tmp_path / "big.png", "PNG", (20, 20))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 250)
    record = scan_dataset(tmp_path).records[0]
    assert record.status == FileStatus.SKIPPED
    assert record.reason == RecordReason.PIXEL_LIMIT


def test_permission_failure_is_recorded(tmp_path, monkeypatch):
    make_image(tmp_path / "blocked.png", "PNG")

    def denied(*args, **kwargs):
        raise PermissionError("private path")

    monkeypatch.setattr(Image, "open", denied)
    record = scan_dataset(tmp_path).records[0]
    assert record.status == FileStatus.UNREADABLE
    assert record.reason == RecordReason.FILESYSTEM_ERROR
    assert "private path" not in record.model_dump_json()


def test_symlinks_not_followed(tmp_path):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    make_image(tmp_path / "outside.png", "PNG")
    make_image(dataset / "ok.png", "PNG")
    (dataset / "external.png").symlink_to(tmp_path / "outside.png")
    (dataset / "loop").symlink_to(dataset, target_is_directory=True)
    result = scan_dataset(dataset)
    assert [r.relative_path for r in result.records] == ["ok.png"]
    assert {x.relative_path: x.reason for x in result.discovery_issues} == {
        "external.png": "symlink_skipped",
        "loop": "symlink_skipped",
    }


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Requires POSIX FIFO")
def test_fifo_is_skipped(tmp_path):
    os.mkfifo(tmp_path / "stream.png")
    result = scan_dataset(tmp_path)
    assert not result.records
    assert result.discovery_issues[0].reason == "non_regular_file_skipped"


def test_invalid_root_and_limit(tmp_path):
    with pytest.raises(FileNotFoundError):
        scan_dataset(tmp_path / "missing")
    path = tmp_path / "file"
    path.touch()
    with pytest.raises(NotADirectoryError):
        scan_dataset(path)
    with pytest.raises(ValueError):
        scan_dataset(tmp_path, max_pixels=0)


def test_empty_directory(tmp_path):
    result = scan_dataset(tmp_path)
    assert not result.records
    assert result.summary.total_files == 0


def test_relative_paths_and_no_mutation(tmp_path):
    file = tmp_path / "sub" / "name space.png"
    make_image(file, "PNG")
    before = file.read_bytes()
    result = scan_dataset(tmp_path)
    assert result.records[0].relative_path == "sub/name space.png"
    assert str(tmp_path) not in result.model_dump_json()
    assert file.read_bytes() == before


def test_unreadable_directory_is_reported(tmp_path, monkeypatch):
    def denied_walk(root, *, topdown, onerror, followlinks):
        assert followlinks is False
        onerror(PermissionError(13, "not accessible", str(root / "blocked")))
        yield str(root), [], []

    monkeypatch.setattr(os, "walk", denied_walk)
    result = scan_dataset(tmp_path)
    assert result.summary.discovery_issues == 1
    assert result.discovery_issues[0].relative_path == "blocked"
    assert result.discovery_issues[0].reason == "directory_unreadable"


def test_png_without_idat_does_not_abort_scan(tmp_path):
    import zlib

    def chunk(tag, payload):
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    (tmp_path / "no-idat.png").write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0))
        + chunk(b"IEND", b"")
    )
    make_image(tmp_path / "valid.png", "PNG")
    result = scan_dataset(tmp_path)
    assert result.summary.readable == 1
    assert result.summary.unreadable == 1
    assert result.records[0].reason == RecordReason.DECODE_FAILED


def test_encoded_file_limit_before_pillow_open(tmp_path, monkeypatch):
    path = tmp_path / "sample.webp"
    make_image(path, "WEBP")
    size = path.stat().st_size

    def should_not_open(*args, **kwargs):
        pytest.fail("Encoded file limit must be enforced before Pillow opens the file")

    monkeypatch.setattr(Image, "open", should_not_open)
    record = scan_dataset(tmp_path, max_file_bytes=size - 1).records[0]
    assert record.status == FileStatus.SKIPPED
    assert record.reason == RecordReason.FILE_SIZE_LIMIT
    assert record.size_bytes == size


def test_verify_and_decode_use_single_handle_and_close_it(tmp_path, monkeypatch):
    make_image(tmp_path / "valid.png", "PNG")
    original_open = Image.open
    handles = []

    def track_open(source, *args, **kwargs):
        handles.append(source)
        return original_open(source, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track_open)
    assert scan_dataset(tmp_path).records[0].readable is True
    assert len(handles) == 2
    assert handles[0] is handles[1]
    assert handles[0].closed


def test_replaced_path_not_read_as_original(tmp_path, monkeypatch):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    candidate = dataset / "candidate.png"
    outside = tmp_path / "outside.png"
    make_image(candidate, "PNG", (3, 2))
    make_image(outside, "PNG", (7, 5))
    original_open = Image.open
    handles = []

    def replace_after_open(source, *args, **kwargs):
        image = original_open(source, *args, **kwargs)
        handles.append(source)
        if len(handles) == 1:
            candidate.unlink()
            candidate.symlink_to(outside)
        return image

    monkeypatch.setattr(Image, "open", replace_after_open)
    record = scan_dataset(dataset).records[0]
    assert record.status == FileStatus.SKIPPED
    assert record.reason == RecordReason.FILE_CHANGED
    assert handles[0] is handles[1]
    assert handles[0].closed


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, float("nan"), float("inf")])
def test_reject_non_positive_integer_limits(tmp_path, limit):
    with pytest.raises(ValueError, match="max_pixels"):
        scan_dataset(tmp_path, max_pixels=limit)
    with pytest.raises(ValueError, match="max_file_bytes"):
        scan_dataset(tmp_path, max_file_bytes=limit)


def test_root_traversal_failure_not_reported_as_empty(tmp_path, monkeypatch):
    def denied_walk(root, *, topdown, onerror, followlinks):
        onerror(PermissionError(13, "not accessible", str(root)))
        yield str(root), [], []

    monkeypatch.setattr(os, "walk", denied_walk)
    with pytest.raises(PermissionError):
        scan_dataset(tmp_path)


def test_pillow_bomb_error_is_skipped(tmp_path, monkeypatch):
    make_image(tmp_path / "big.png", "PNG", (20, 20))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    result = scan_dataset(tmp_path)
    assert result.records[0].status == FileStatus.SKIPPED
    assert result.records[0].reason == RecordReason.PIXEL_LIMIT


def test_replaced_leaf_symlink_not_decoded(tmp_path, monkeypatch):
    from visionaudit import scanner

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    candidate = dataset / "candidate.png"
    outside = tmp_path / "outside.png"
    make_image(candidate, "PNG")
    make_image(outside, "PNG")
    original_opener = scanner._open_no_follow

    def swap_before_open(path, flags):
        candidate.unlink()
        candidate.symlink_to(outside)
        return original_opener(path, flags)

    def should_not_decode(*args, **kwargs):
        pytest.fail("Replaced path must not reach Pillow")

    monkeypatch.setattr(scanner, "_open_no_follow", swap_before_open)
    monkeypatch.setattr(Image, "open", should_not_decode)
    record = scan_dataset(dataset).records[0]
    assert record.status != FileStatus.READABLE
    assert record.reason in {RecordReason.FILESYSTEM_ERROR, RecordReason.FILE_CHANGED}


def test_file_handle_closed_even_when_open_fails(tmp_path, monkeypatch):
    (tmp_path / "corrupt.jpg").write_bytes(b"not an image")
    original_open = Image.open
    handles = []

    def track_open(source, *args, **kwargs):
        handles.append(source)
        return original_open(source, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track_open)
    assert scan_dataset(tmp_path).records[0].status == FileStatus.UNREADABLE
    assert len(handles) == 1
    assert handles[0].closed


@pytest.mark.skipif(os.name != "posix", reason="Requires POSIX byte filenames")
def test_non_utf8_paths_do_not_break_json(tmp_path):
    import json

    bad_file = os.fsencode(tmp_path) + b"/bad-\xff.png"
    bad_dir = os.fsencode(tmp_path) + b"/dir-\xfe"
    with open(bad_file, "wb") as stream:
        stream.write(b"invalid")
    os.mkdir(bad_dir)
    make_image(tmp_path / "valid.png", "PNG")
    result = scan_dataset(tmp_path)
    report = json.loads(result.model_dump_json())
    assert report["summary"]["readable"] == 1
    assert report["summary"]["discovery_issues"] == 2
    assert {i["reason"] for i in report["discovery_issues"]} == {"invalid_filename_encoding"}


def test_parent_replaced_after_discovery_not_decoded(tmp_path, monkeypatch):
    import os

    from visionaudit import scanner

    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        pytest.skip("requires no-follow directory descriptors")
    root = tmp_path / "dataset"
    nested = root / "nested"
    nested.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    Image.new("RGB", (10, 10), "red").save(nested / "a.png")
    Image.new("RGB", (10, 10), "blue").save(outside / "a.png")
    original = scanner.discover_files

    def mutate(root, issues):
        path = next(original(root, issues))
        nested.rename(root / "old")
        nested.symlink_to(outside, target_is_directory=True)
        yield path

    def no_decode(*args, **kwargs):
        pytest.fail("external image must not be decoded")

    monkeypatch.setattr(scanner, "discover_files", mutate)
    monkeypatch.setattr(Image, "open", no_decode)
    result = scanner.scan_dataset(root)
    assert result.summary.readable == 0
    assert result.summary.unreadable == 1
