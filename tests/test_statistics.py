"""Class and split distributions are based on valid objects, not assumptions."""

import pytest
from test_annotations import image, label

from visionaudit import AnnotationConfig, SplitConfig, StatisticsConfig, scan_dataset


def test_metadata_only_stats(tmp_path):
    image(tmp_path, "train/a.png", (100, 80))
    image(tmp_path, "test/b.jpg", (50, 60))
    label(tmp_path, "train/bad.png", "bad")
    result = scan_dataset(tmp_path, statistics=StatisticsConfig())
    s = result.statistics
    assert s.total_images == 3 and s.readable_images == 2
    assert s.resolution_distribution == {"100x80": 1, "50x60": 1}
    assert s.annotations is None and all(x.valid_objects is None for x in s.splits)
    assert "annotations" not in result.model_dump()


def test_class_counts_zero_missing_split_and_area_distribution(tmp_path):
    for path in ("train/a.png", "train/b.png", "test/c.png", "valid/d.png"):
        image(tmp_path, "images/" + path)
    label(tmp_path, "labels/train/a.txt", "0 .5 .5 .1 .05\n0 .5 .5 .3 .3\n1 .5 .5 .8 .8")
    label(tmp_path, "labels/train/b.txt", "0 .5 .5 .2 .2")
    label(tmp_path, "labels/test/c.txt", "")
    label(tmp_path, "classes.txt", "car\nperson\nbus")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(min_class_objects=2, min_class_proportion=0.1),
    )
    stats = result.statistics
    obj = stats.annotations
    assert obj.valid_objects == 4 and obj.background_images == 1 and obj.missing_annotations == 1
    assert [(c.class_id, c.object_count, c.image_count) for c in obj.class_frequencies] == [
        (0, 3, 2),
        (1, 1, 1),
        (2, 0, 0),
    ]
    assert (
        obj.minority_class_count == 0
        and obj.majority_class_count == 3
        and obj.imbalance_ratio is None
    )
    assert obj.underrepresented_classes == (1, 2)
    assert obj.bbox_area_distribution == {
        "small_lt_0.01": 1,
        "medium_0.01_to_lt_0.10": 2,
        "large_ge_0.10": 1,
    }
    test = next(s for s in stats.splits if s.split == "test")
    assert test.valid_objects == 0 and test.missing_classes == (0, 1, 2)
    assert all(c.proportion is None for c in test.class_distribution)
    counts = {i.relative_path: i.valid_objects for i in obj.objects_per_image}
    assert counts["images/valid/d.png"] is None
    assert counts["images/test/c.png"] == 0


def test_no_class_mapping_assumes_no_unobserved_classes(tmp_path):
    image(tmp_path, "images/train/a.png")
    label(tmp_path, "labels/train/a.txt", "7 .5 .5 .2 .2\n9 .5 .5 .4 .4")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo"),
        statistics=StatisticsConfig(min_class_objects=1, min_class_proportion=0),
    )
    obj = result.statistics.annotations
    assert [c.class_id for c in obj.class_frequencies] == [7, 9]
    assert obj.imbalance_ratio == 1
    assert not obj.class_mapping_known
    assert not obj.underrepresented_classes
    assert all(s.missing_classes is None for s in result.statistics.splits)


def test_split_distribution_differences(tmp_path):
    image(tmp_path, "images/train/a.png")
    image(tmp_path, "images/test/b.png")
    label(tmp_path, "labels/train/a.txt", "0 .5 .5 .2 .2")
    label(tmp_path, "labels/test/b.txt", "1 .5 .5 .2 .2")
    label(tmp_path, "classes.txt", "a\nb")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(splits=SplitConfig(auto_detect=True)),
    )
    train = next(s for s in result.statistics.splits if s.split == "train")
    assert train.missing_classes == (1,)
    assert train.class_distribution[0].difference_from_overall == pytest.approx(0.5)
    assert train.class_distribution[1].difference_from_overall == pytest.approx(-0.5)


def test_background_only_known_classes(tmp_path):
    image(tmp_path, "images/a.png")
    label(tmp_path, "labels/a.txt", "")
    label(tmp_path, "classes.txt", "one\ntwo")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(),
    )
    assert result.statistics.annotations.valid_objects == 0
    assert result.statistics.annotations.imbalance_ratio is None
    assert [c.object_count for c in result.statistics.annotations.class_frequencies] == [0, 0]


def test_missing_class_unknown_when_split_annotation_missing_or_invalid(tmp_path):
    for s in ("train", "test", "val"):
        image(tmp_path, f"images/{s}/a.png")
    label(tmp_path, "labels/train/a.txt", "0 .5 .5 .2 .2\n1 0 .5 .2 .2")
    label(tmp_path, "labels/val/a.txt", "")
    label(tmp_path, "classes.txt", "car\nperson")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(),
    )
    splits = {s.split: s for s in result.statistics.splits}
    assert not splits["train"].class_coverage_complete
    assert splits["train"].missing_classes is None
    assert not splits["test"].class_coverage_complete
    assert splits["test"].missing_classes is None
    assert splits["validation"].class_coverage_complete
    assert splits["validation"].missing_classes == (0, 1)


def test_missing_and_symlink_statistics_scope_not_empty_success(tmp_path):
    image(tmp_path, "real/a.png")
    missing = scan_dataset(tmp_path, statistics=StatisticsConfig(image_dir="missing"))
    assert missing.statistics.total_images == 0
    assert missing.statistics.scope_issue == "missing_file"
    assert not missing.statistics.coverage_complete
    (tmp_path / "empty").mkdir()
    empty = scan_dataset(tmp_path, statistics=StatisticsConfig(image_dir="empty"))
    assert empty.statistics.total_images == 0
    assert empty.statistics.coverage_complete
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    linked = scan_dataset(tmp_path, statistics=StatisticsConfig(image_dir="link"))
    assert linked.statistics.scope_issue == "unsafe_symlink"
    assert not linked.statistics.coverage_complete


def test_box_size_distribution_exact_rational_boundaries(tmp_path):
    from test_annotations import box, coco_file, row

    image(tmp_path, "images/a.png", size=(9, 100))
    image(tmp_path, "images/b.png", size=(9, 10))
    coco_file(
        tmp_path,
        [row(1, "a.png", 9, 100), row(2, "b.png", 9, 10)],
        [
            box(1, 1, bbox=[0, 0, 1, 9]),
            box(2, 2, bbox=[0, 0, 1, 9]),
        ],
    )
    result = scan_dataset(
        tmp_path, annotations=AnnotationConfig(format="coco"), statistics=StatisticsConfig()
    )
    assert result.statistics.annotations.bbox_area_distribution == {
        "small_lt_0.01": 0,
        "medium_0.01_to_lt_0.10": 1,
        "large_ge_0.10": 1,
    }


def test_extended_model_rejects_coherent_but_false_class_counts(tmp_path):
    from pydantic import ValidationError

    image(tmp_path, "images/train/a.png")
    label(tmp_path, "labels/train/a.txt", "0 .5 .5 .2 .2")
    label(tmp_path, "classes.txt", "a\nb")
    result = scan_dataset(
        tmp_path,
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(),
    )
    data = result.model_dump()
    classes = data["statistics"]["annotations"]["class_frequencies"]
    # Swap class counts in both overall and split evidence; all scalar totals
    # still agree, but the individual validated object belongs to class 0.
    for key in ("object_count", "image_count", "proportion"):
        classes[0][key], classes[1][key] = classes[1][key], classes[0][key]
    split = data["statistics"]["splits"][0]
    for key in ("object_count", "image_count", "proportion"):
        split["class_distribution"][0][key], split["class_distribution"][1][key] = (
            split["class_distribution"][1][key],
            split["class_distribution"][0][key],
        )
    split["missing_classes"] = (0,)
    with pytest.raises(ValidationError, match="class counts disagree with annotation evidence"):
        type(result).model_validate(data)
