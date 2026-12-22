"""Synthetic detection datasets: validity, alignment, safe reads and coverage."""

import json

import pytest
from PIL import Image
from pydantic import ValidationError

from visionaudit import (
    AnnotationConfig,
    DuplicateConfig,
    QualityConfig,
    StatisticsConfig,
    scan_dataset,
)
from visionaudit.annotation_models import AnnotationReport
from visionaudit.extended_models import QualityDuplicateExtendedScanResult


def image(root, name, size=(100, 80)):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with Image.new("RGB", size, "navy") as im:
        im.save(path)
    return path


def label(root, name, contents):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def coco_file(root, images, annotations, categories=None):
    path = root / "annotations.json"
    path.write_text(
        json.dumps(
            {
                "images": images,
                "annotations": annotations,
                "categories": categories
                if categories is not None
                else [{"id": 7, "name": "car"}, {"id": 41, "name": "person"}],
            }
        )
    )
    return path


def row(i, filename, width=100, height=80):
    return {"id": i, "file_name": filename, "width": width, "height": height}


def box(i, iid, cid=7, bbox=None):
    return {
        "id": i,
        "image_id": iid,
        "category_id": cid,
        "bbox": bbox if bbox is not None else [10, 10, 20, 20],
    }


def validate(root, kind="yolo", **kwargs):
    return scan_dataset(root, annotations=AnnotationConfig(format=kind, **kwargs)).annotations


def codes(report):
    return {i.code for i in report.issues}


def test_yolo_nested_background_missing_orphan_and_class_mapping(tmp_path):
    image(tmp_path, "images/train/nested/a.png")
    image(tmp_path, "images/train/b.png")
    image(tmp_path, "images/test/c.png")
    label(tmp_path, "labels/train/nested/a.txt", "0 0.5 0.5 0.2 0.4\n1 0.2 0.4 0.1 0.1")
    label(tmp_path, "labels/train/b.txt", " \n")
    label(tmp_path, "labels/orphan.txt", "0 0.5 0.5 .2 .2")
    label(tmp_path, "classes.txt", "car\nperson\nbus\n")
    report = validate(tmp_path, class_file="classes.txt")
    assert report.summary.annotated_images == 1
    assert report.summary.background_images == 1
    assert report.summary.missing_annotations == 1
    assert report.summary.valid_records == 2
    assert report.summary.invalid_records == 0
    assert not report.summary.coverage_complete
    assert {"missing_annotation", "orphan_annotation"} <= codes(report)
    assert [(c.class_id, c.name) for c in report.categories] == [
        (0, "car"),
        (1, "person"),
        (2, "bus"),
    ]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("0 0.5 0.5 0.2", "malformed_annotation_line"),
        ("0 0.5 0.5 0.2 0.2 garbage", "malformed_annotation_line"),
        ("0 0.5 0.5 0.2 0.2 0.3 0.3", "unsupported_annotation_fields"),
        ("-1 0.5 0.5 0.2 0.2", "invalid_class_id"),
        ("0.5 0.5 0.5 0.2 0.2", "invalid_class_id"),
        ("3 0.5 0.5 0.2 0.2", "unknown_class_id"),
        ("0 text 0.5 0.2 0.2", "nonnumeric_bbox"),
        ("0 nan 0.5 0.2 0.2", "nonfinite_bbox"),
        ("0 0.5 inf 0.2 0.2", "nonfinite_bbox"),
        ("0 0.5 0.5 0 0.2", "nonpositive_bbox"),
        ("0 0.5 0.5 -0.1 0.2", "nonpositive_bbox"),
        ("0 -0.1 0.5 0.2 0.2", "bbox_out_of_bounds"),
        ("0 0.95 0.5 0.2 0.2", "bbox_out_of_bounds"),
        ("0 0.5 0.5 1.1 0.2", "bbox_out_of_bounds"),
    ],
)
def test_yolo_invalid_records(tmp_path, line, expected):
    image(tmp_path, "images/a.png")
    label(tmp_path, "labels/a.txt", line)
    label(tmp_path, "classes.txt", "car")
    report = validate(tmp_path, class_file="classes.txt")
    assert expected in codes(report)
    assert report.summary.valid_records == 0
    if expected == "unsupported_annotation_fields":
        assert report.summary.skipped_records == 1
        assert report.summary.partial_images == 1
        assert not report.summary.coverage_complete
    else:
        assert report.summary.invalid_records == 1
        assert report.summary.invalid_images == 1


def test_yolo_repeated_and_boundary_and_unmapped_class(tmp_path):
    image(tmp_path, "images/a.png")
    label(tmp_path, "labels/a.txt", "99 .5 .5 1.0 1\n99 0.5 0.5 1 1\n")
    report = validate(tmp_path)
    assert not report.categories_known
    assert report.summary.valid_records == 1
    assert report.summary.invalid_records == 1
    assert codes(report) == {"repeated_annotation"}
    assert report.images[0].objects[0].area_fraction == 1.0


def test_ambiguous_stems_and_custom_dirs(tmp_path):
    image(tmp_path, "pictures/nested/a.jpg")
    image(tmp_path, "pictures/nested/a.png")
    label(tmp_path, "tags/nested/a.txt", "0 .5 .5 .2 .2")
    report = validate(tmp_path, image_dir="pictures", label_dir="tags")
    assert report.summary.uninspected_images == 2
    assert report.summary.valid_records == 0
    assert "ambiguous_image_or_label_stem" in codes(report)
    assert "orphan_annotation" not in codes(report)


def test_resource_limit_and_symlink(tmp_path):
    image(tmp_path, "images/a.png")
    image(tmp_path, "images/b.png")
    label(tmp_path, "labels/a.txt", "0 .5 .5 .2 .2")
    outside = label(tmp_path, "outside.txt", "0 .5 .5 .2 .2")
    (tmp_path / "labels/b.txt").symlink_to(outside)
    report = validate(tmp_path, max_annotation_bytes=5)
    assert {"annotation_size_limit", "unsafe_symlink"} <= codes(report)
    assert report.summary.uninspected_images == 2
    assert report.summary.valid_records == 0
    assert not report.summary.coverage_complete


def test_coco_valid_noncontiguous_background_and_missing(tmp_path):
    for name in ("a", "b", "c"):
        image(tmp_path, f"images/{name}.png")
    coco_file(tmp_path, [row(1, "a.png"), row(2, "b.png")], [box(8, 1), box(9, 1, 41)])
    result = validate(tmp_path, "coco")
    assert result.categories_known
    assert [c.class_id for c in result.categories] == [7, 41]
    assert result.summary.valid_records == 2
    assert result.summary.annotated_images == 1
    assert result.summary.background_images == 1
    assert result.summary.missing_annotations == 1
    assert not result.summary.coverage_complete


@pytest.mark.parametrize(
    ("bbox", "expected"),
    [
        ([1, 2, 3], "invalid_bbox_record"),
        ([1, 2, 3, 4, 5], "invalid_bbox_record"),
        ([True, 2, 3, 4], "invalid_bbox_record"),
        (["1", 2, 3, 4], "invalid_bbox_record"),
        ([float("nan"), 2, 3, 4], "nonfinite_bbox"),
        ([1, float("inf"), 3, 4], "nonfinite_bbox"),
        ([-1, 2, 3, 4], "bbox_out_of_bounds"),
        ([1, 2, 0, 4], "nonpositive_bbox"),
        ([1, 2, 3, -4], "nonpositive_bbox"),
        ([90, 2, 20, 4], "bbox_out_of_bounds"),
        ([1, 75, 3, 10], "bbox_out_of_bounds"),
    ],
)
def test_coco_bad_box(tmp_path, bbox, expected):
    image(tmp_path, "images/a.png")
    coco_file(tmp_path, [row(1, "a.png")], [box(1, 1, bbox=bbox)])
    result = validate(tmp_path, "coco")
    assert result.summary.invalid_records == 1 and result.summary.valid_records == 0
    assert expected in codes(result)


def test_coco_unknown_refs_and_duplicate_annotations(tmp_path):
    image(tmp_path, "images/a.png")
    coco_file(
        tmp_path,
        [row(1, "a.png")],
        [
            box(1, 1),
            box(2, 1),
            box(3, 89),
            box(4, 1, 101),
            box(5, 1),
            box(5, 1),
            {"id": 6, "image_id": 1, "category_id": 7, "segmentation": [[0, 0, 1, 1]]},
        ],
    )
    report = validate(tmp_path, "coco")
    assert report.summary.valid_records == 1
    assert report.summary.invalid_records == 5
    assert report.summary.skipped_records == 1
    assert {
        "repeated_annotation",
        "invalid_image_reference",
        "invalid_category_reference",
        "duplicate_annotation_id",
        "unsupported_annotation_type",
    } <= codes(report)


def test_coco_duplicate_image_and_category_ids(tmp_path):
    image(tmp_path, "images/a.png")
    image(tmp_path, "images/b.png")
    coco_file(
        tmp_path,
        [row(1, "a.png"), row(1, "b.png")],
        [box(1, 1)],
        [{"id": 7, "name": "car"}, {"id": 7, "name": "bus"}],
    )
    report = validate(tmp_path, "coco")
    assert {"duplicate_image_id", "duplicate_category_id", "invalid_image_reference"} <= codes(
        report
    )
    assert report.summary.uninspected_images == 2
    assert not report.categories_known


def test_coco_path_traversal_missing_dimension_mismatch(tmp_path):
    image(tmp_path, "images/a.png")
    image(tmp_path, "outside.png")
    coco_file(
        tmp_path,
        [
            row(1, "a.png", width=99),
            row(2, "../outside.png"),
            row(3, "missing.png"),
            row(4, "/etc/passwd"),
        ],
        [box(1, 1), box(2, 2), box(3, 3), box(4, 4)],
    )
    report = validate(tmp_path, "coco")
    assert {
        "image_dimension_mismatch",
        "unsafe_or_invalid_image_path",
        "missing_image_file",
        "image_geometry_unavailable",
    } <= codes(report)
    assert not report.summary.coverage_complete
    assert report.summary.valid_records == 0
    assert report.summary.skipped_records == 4
    assert any(i.image_path == "images/missing.png" for i in report.issues)


@pytest.mark.parametrize(
    "content", ["{", '{"images":[],"images":[]}', '{"images":{},"annotations":[],"categories":[]}']
)
def test_coco_malformed_manifest_not_background(tmp_path, content):
    image(tmp_path, "images/a.png")
    label(tmp_path, "annotations.json", content)
    report = validate(tmp_path, "coco")
    assert not report.summary.coverage_complete
    assert report.summary.background_images == 0
    assert report.summary.uninspected_images == 1


def test_coco_orientation_policy(tmp_path):
    p = tmp_path / "images/a.jpg"
    p.parent.mkdir()
    exif = Image.Exif()
    exif[274] = 6
    with Image.new("RGB", (40, 80)) as im:
        im.save(p, exif=exif)
    coco_file(tmp_path, [row(1, "a.jpg", 80, 40)], [box(1, 1, bbox=[60, 0, 20, 30])])
    decoded = validate(tmp_path, "coco", coordinate_space="decoded")
    display = validate(tmp_path, "coco", coordinate_space="display")
    assert "image_dimension_mismatch" in codes(decoded)
    assert display.summary.valid_records == 1
    assert display.images[0].dimensions.width == 80


@pytest.mark.parametrize("bad", ["../secret", "/etc/passwd", "C:/external", "a\\b"])
def test_annotation_config_rejects_unsafe_paths(bad):
    with pytest.raises(ValidationError):
        AnnotationConfig(format="coco", annotation_file=bad)


def test_empty_dataset(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "labels").mkdir()
    report = validate(tmp_path)
    assert report.summary.image_candidates == 0 and report.summary.coverage_complete
    coco_file(tmp_path, [], [], [])
    coco = validate(tmp_path, "coco")
    assert coco.summary.image_candidates == 0 and coco.summary.coverage_complete


def test_unreadable_image_and_oversized_coco(tmp_path):
    label(tmp_path, "images/a.png", "bad")
    label(tmp_path, "labels/a.txt", "0 .5 .5 .2 .2")
    report = validate(tmp_path)
    assert "image_unreadable" in codes(report)
    assert report.summary.valid_records == 0
    coco_file(tmp_path, [row(1, "a.png")], [box(1, 1)])
    oversized = validate(tmp_path, "coco", max_annotation_bytes=10)
    assert "annotation_size_limit" in codes(oversized)
    assert not oversized.summary.coverage_complete


def test_combined_modes_preserve_existing_json(tmp_path):
    image(tmp_path, "images/train/a.png")
    label(tmp_path, "labels/train/a.txt", "0 .5 .5 .2 .2")
    base = scan_dataset(tmp_path, quality=QualityConfig(), duplicates=DuplicateConfig())
    result = scan_dataset(
        tmp_path,
        quality=QualityConfig(),
        duplicates=DuplicateConfig(),
        annotations=AnnotationConfig(format="yolo"),
        statistics=StatisticsConfig(),
    )
    assert isinstance(result, QualityDuplicateExtendedScanResult)
    old = json.loads(base.model_dump_json())
    new = json.loads(result.model_dump_json())
    assert {key: new[key] for key in old} == old
    assert type(result).model_validate_json(result.model_dump_json()) == result
    assert (
        AnnotationReport.model_validate_json(result.annotations.model_dump_json())
        == result.annotations
    )


@pytest.mark.parametrize(
    "line",
    [
        "0 0 0.5 1e-12 .2",
        "0 1 0.5 1e-12 .2",
        "0 0.0000000000001 0.5 0.000000000001 .2",
        "0 0.5 0 .2 1e-12",
    ],
)
def test_yolo_tiny_positive_box_cannot_start_outside_canvas(tmp_path, line):
    image(tmp_path, "images/a.png")
    label(tmp_path, "labels/a.txt", line)
    result = validate(tmp_path)
    assert result.summary.valid_records == 0
    assert "bbox_out_of_bounds" in codes(result)


@pytest.mark.parametrize("bbox", [[100, 0, 1e-9, 1], [0, 80, 1, 1e-9], [0, 0, 100.00000000001, 80]])
def test_coco_tiny_box_beyond_outer_edge_invalid(tmp_path, bbox):
    image(tmp_path, "images/a.png")
    coco_file(tmp_path, [row(1, "a.png")], [box(1, 1, bbox=bbox)])
    result = validate(tmp_path, "coco")
    assert result.summary.valid_records == 0
    assert "bbox_out_of_bounds" in codes(result)


def test_annotation_file_observed_mutation_never_produces_valid_objects(tmp_path, monkeypatch):
    from visionaudit import annotations

    image(tmp_path, "images/a.png")
    path = label(tmp_path, "labels/a.txt", "0 .5 .5 .2 .2")
    original = annotations._safe_path
    calls = 0

    def changed(root, relative, **kwargs):
        nonlocal calls
        if relative == "labels/a.txt":
            calls += 1
            if calls == 2:
                path.write_text("1 .5 .5 .2 .2")
        return original(root, relative, **kwargs)

    monkeypatch.setattr(annotations, "_safe_path", changed)
    result = validate(tmp_path)
    assert result.summary.valid_records == 0
    assert result.summary.uninspected_images == 1
    assert "file_changed" in codes(result)


def test_annotation_record_models_reject_missing_canvas_and_double_count(tmp_path):
    from visionaudit.annotation_models import AnnotationImageResult, ObjectRecord

    with pytest.raises(ValidationError, match="canvas"):
        AnnotationImageResult(
            relative_path="a.png",
            status="annotated",
            objects=(ObjectRecord(class_id=0, record_index=1, area_fraction=0.5),),
        )
    image(tmp_path, "images/a.png")
    label(tmp_path, "labels/a.txt", "0 .5 .5 .2 .2\n0 .5 .5 .2 .2")
    report = validate(tmp_path)
    data = report.model_dump()
    data["issues"] = data["issues"] + (data["issues"][0],)
    with pytest.raises(ValidationError, match="counted more than once"):
        AnnotationReport.model_validate(data)


def test_coco_invalid_unicode_category_does_not_prevent_json_report(tmp_path):
    image(tmp_path, "images/a.png")
    coco_file(tmp_path, [row(1, "a.png")], [box(1, 1)], [{"id": 7, "name": "bad\ud800"}])
    report = validate(tmp_path, "coco")
    assert "invalid_category" in codes(report)
    assert "invalid_category_reference" in codes(report)
    assert not report.categories_known
    assert json.loads(report.model_dump_json())["summary"]["valid_records"] == 0
