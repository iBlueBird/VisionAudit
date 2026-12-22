"""Compose opt-in Step 4 reports without changing earlier output modes."""

from collections import Counter, defaultdict
from pathlib import PurePosixPath

from pydantic import model_serializer, model_validator

from visionaudit.annotation_models import AnnotationReport
from visionaudit.duplicate_models import (
    DuplicateScanResult,
    QualityDuplicateScanResult,
    assign_split,
)
from visionaudit.models import FileStatus, RecordReason, ScanResult
from visionaudit.quality_models import QualityScanResult
from visionaudit.statistics import DatasetStatistics


class ExtendedScanResult(ScanResult):
    annotations: AnnotationReport | None = None
    statistics: DatasetStatistics | None = None

    @model_validator(mode="after")
    def validate_extended_reports(self) -> "ExtendedScanResult":
        def selected(directory):
            return {
                r.relative_path: r
                for r in self.records
                if r.reason != RecordReason.UNSUPPORTED_EXTENSION
                and PurePosixPath(r.relative_path).is_relative_to(directory)
            }

        annotation_rows = {}
        if self.annotations is not None:
            annotation_rows = {r.relative_path: r for r in self.annotations.images}
            expected = selected(self.annotations.config.image_dir)
            if set(annotation_rows) != set(
                expected
            ) or self.annotations.discovery_issue_count != len(self.discovery_issues):
                raise ValueError("annotation coverage does not match scanner inventory")
            for path, row in annotation_rows.items():
                source = expected[path]
                if (row.dimensions is not None) != (source.status == FileStatus.READABLE):
                    raise ValueError("annotation canvas does not match image readability")
                if row.dimensions is not None and (
                    row.dimensions.width * row.dimensions.height != source.width * source.height
                ):
                    raise ValueError("annotation canvas area does not match scanner metadata")
        if self.statistics is None:
            return self
        stats = self.statistics
        if stats.config.image_dir is None or stats.config.splits is None:
            raise ValueError("statistics require a resolved image directory and split policy")
        expected = selected(stats.config.image_dir)
        if (
            stats.total_images != len(expected)
            or stats.readable_images
            != sum(r.status == FileStatus.READABLE for r in expected.values())
            or stats.discovery_issue_count != len(self.discovery_issues)
        ):
            raise ValueError("statistics do not match scanner inventory")
        if (
            isinstance(self, DuplicateScanResult)
            and stats.config.splits != self.duplicates.config.splits
        ):
            raise ValueError("statistics and duplicate split policies disagree")
        if (self.annotations is None) != (stats.annotations is None):
            raise ValueError("statistics annotation evidence is inconsistent")
        split_for = {p: assign_split(p, stats.config.splits).split for p in expected}
        split_counts = Counter(split_for.values())
        readable_counts = Counter(
            split_for[p] for p, r in expected.items() if r.status == FileStatus.READABLE
        )
        if any(
            s.images != split_counts[s.split] or s.readable_images != readable_counts[s.split]
            for s in stats.splits
        ):
            raise ValueError("split image counts disagree with inventory")
        if self.annotations is None:
            return self
        if set(expected) != set(annotation_rows):
            raise ValueError("statistics and annotation scopes disagree")
        objects = stats.annotations
        summary = self.annotations.summary
        for key in (
            "annotated_images",
            "background_images",
            "missing_annotations",
            "invalid_images",
            "partial_images",
            "uninspected_images",
            "valid_records",
            "invalid_records",
            "skipped_records",
            "coverage_complete",
        ):
            if getattr(objects, key) != getattr(summary, key):
                raise ValueError("statistics do not match annotation summary")
        if objects.class_mapping_known != self.annotations.categories_known:
            raise ValueError("statistics class mapping coverage disagrees")
        per_image = {r.relative_path: r for r in objects.objects_per_image}
        if set(per_image) != set(annotation_rows) or len(per_image) != len(
            objects.objects_per_image
        ):
            raise ValueError("statistics per-image rows disagree with inventory")
        class_totals = Counter()
        class_images = Counter()
        split_objects = defaultdict(Counter)
        split_class_images = defaultdict(Counter)
        for path, row in annotation_rows.items():
            expected_count = None if row.status in ("missing", "uninspected") else len(row.objects)
            info = per_image[path]
            if (info.status, info.valid_objects) != (row.status, expected_count):
                raise ValueError("statistics per-image object count disagrees with annotations")
            counts = Counter(o.class_id for o in row.objects)
            class_totals.update(counts)
            class_images.update(counts.keys())
            split_objects[split_for[path]].update(counts)
            split_class_images[split_for[path]].update(counts.keys())
        names = {c.class_id: c.name for c in self.annotations.categories}
        ids = set(class_totals) | (set(names) if self.annotations.categories_known else set())
        if {c.class_id for c in objects.class_frequencies} != ids:
            raise ValueError("statistics classes disagree with valid annotation records")
        for c in objects.class_frequencies:
            if (c.name, c.object_count, c.image_count) != (
                names.get(c.class_id),
                class_totals[c.class_id],
                class_images[c.class_id],
            ):
                raise ValueError("statistics class counts disagree with annotation evidence")
        for split in stats.splits:
            if any(
                (c.object_count, c.image_count)
                != (
                    split_objects[split.split][c.class_id],
                    split_class_images[split.split][c.class_id],
                )
                for c in split.class_distribution
            ):
                raise ValueError("split class counts disagree with annotation evidence")
        return self

    @model_serializer(mode="wrap")
    def serialize_optional_reports(self, handler):
        data = handler(self)
        if self.annotations is None:
            data.pop("annotations", None)
        if self.statistics is None:
            data.pop("statistics", None)
        return data


class QualityExtendedScanResult(ExtendedScanResult, QualityScanResult):
    pass


class DuplicateExtendedScanResult(ExtendedScanResult, DuplicateScanResult):
    pass


class QualityDuplicateExtendedScanResult(ExtendedScanResult, QualityDuplicateScanResult):
    pass
