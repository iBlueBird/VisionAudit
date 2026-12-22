"""Descriptive image and detection statistics; no automatic balancing."""

import math
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    NonNegativeInt,
    field_validator,
    model_validator,
)

from visionaudit.annotation_models import AnnotationReport, ImageState, relative_path
from visionaudit.duplicate_models import KNOWN_SPLITS, DatasetSplit, SplitConfig, assign_split
from visionaudit.models import FileStatus, RecordReason, ScanResult


class StatisticsConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    image_dir: str | None = None
    splits: SplitConfig | None = None
    min_class_objects: Annotated[int, Field(ge=0, strict=True)] = 10
    min_class_proportion: Annotated[FiniteFloat, Field(ge=0, le=1, strict=True)] = 0.01

    @field_validator("image_dir")
    @classmethod
    def validate_dir(cls, value: str | None) -> str | None:
        return relative_path(value, allow_root=True) if value is not None else None


class ImageObjectCount(BaseModel):
    relative_path: str
    status: ImageState
    valid_objects: NonNegativeInt | None


class ClassFrequency(BaseModel):
    class_id: NonNegativeInt
    name: str | None
    object_count: NonNegativeInt
    image_count: NonNegativeInt
    proportion: Annotated[FiniteFloat, Field(ge=0, le=1)] | None
    underrepresented: bool


class SplitClassFrequency(BaseModel):
    class_id: NonNegativeInt
    object_count: NonNegativeInt
    image_count: NonNegativeInt
    proportion: Annotated[FiniteFloat, Field(ge=0, le=1)] | None
    difference_from_overall: Annotated[FiniteFloat, Field(ge=-1, le=1)] | None


class SplitStatistics(BaseModel):
    split: DatasetSplit
    images: NonNegativeInt
    readable_images: NonNegativeInt
    valid_objects: NonNegativeInt | None = None
    class_distribution: tuple[SplitClassFrequency, ...] | None = None
    missing_classes: tuple[int, ...] | None = None
    class_coverage_complete: bool | None = None


class ObjectStatistics(BaseModel):
    annotated_images: NonNegativeInt
    background_images: NonNegativeInt
    missing_annotations: NonNegativeInt
    invalid_images: NonNegativeInt
    partial_images: NonNegativeInt
    uninspected_images: NonNegativeInt
    valid_records: NonNegativeInt
    invalid_records: NonNegativeInt
    skipped_records: NonNegativeInt
    valid_objects: NonNegativeInt
    coverage_complete: bool
    class_mapping_known: bool
    objects_per_image: tuple[ImageObjectCount, ...]
    class_frequencies: tuple[ClassFrequency, ...]
    minority_class_count: NonNegativeInt | None
    majority_class_count: NonNegativeInt | None
    imbalance_ratio: Annotated[FiniteFloat, Field(ge=1)] | None
    underrepresented_classes: tuple[int, ...]
    bbox_area_distribution: dict[str, NonNegativeInt]

    @model_validator(mode="after")
    def validate_object_counts(self) -> "ObjectStatistics":
        if (
            self.valid_records != self.valid_objects
            or sum(r.valid_objects or 0 for r in self.objects_per_image) != self.valid_objects
            or sum(c.object_count for c in self.class_frequencies) != self.valid_objects
            or sum(self.bbox_area_distribution.values()) != self.valid_objects
        ):
            raise ValueError("valid-object totals disagree")
        ids = [c.class_id for c in self.class_frequencies]
        if ids != sorted(set(ids)) or any(
            c.image_count > c.object_count for c in self.class_frequencies
        ):
            raise ValueError("invalid class frequency counts")
        if any(
            c.proportion != (c.object_count / self.valid_objects if self.valid_objects else None)
            for c in self.class_frequencies
        ):
            raise ValueError("class proportions disagree with valid-object totals")
        counts = [c.object_count for c in self.class_frequencies]
        minority, majority = min(counts, default=None), max(counts, default=None)
        if (self.minority_class_count, self.majority_class_count) != (minority, majority):
            raise ValueError("minority/majority counts disagree")
        if self.imbalance_ratio != (
            majority / minority if minority and majority is not None else None
        ):
            raise ValueError("imbalance ratio disagrees with class counts")
        if self.underrepresented_classes != tuple(
            c.class_id for c in self.class_frequencies if c.underrepresented
        ):
            raise ValueError("underrepresentation flags disagree")
        return self


class DatasetStatistics(BaseModel):
    config: StatisticsConfig
    total_images: NonNegativeInt
    readable_images: NonNegativeInt
    resolution_distribution: dict[str, NonNegativeInt]
    discovery_issue_count: NonNegativeInt
    scope_issue: str | None = None
    coverage_complete: bool
    splits: tuple[SplitStatistics, ...]
    annotations: ObjectStatistics | None = None

    @model_validator(mode="after")
    def validate_totals(self) -> "DatasetStatistics":
        if (
            self.readable_images > self.total_images
            or sum(s.images for s in self.splits) != self.total_images
            or sum(s.readable_images for s in self.splits) != self.readable_images
            or sum(self.resolution_distribution.values()) != self.readable_images
            or len({s.split for s in self.splits}) != len(self.splits)
            or any(s.readable_images > s.images for s in self.splits)
        ):
            raise ValueError("image statistics disagree")
        expected_coverage = (
            self.scope_issue is None
            and not self.discovery_issue_count
            and self.readable_images == self.total_images
            and (self.annotations is None or self.annotations.coverage_complete)
        )
        if self.coverage_complete != expected_coverage:
            raise ValueError("statistics coverage disagrees with inspected scope")
        if self.annotations is None:
            if any(
                s.valid_objects is not None
                or s.class_distribution is not None
                or s.missing_classes is not None
                or s.class_coverage_complete is not None
                for s in self.splits
            ):
                raise ValueError("metadata-only statistics cannot include class counts")
        else:
            if (
                len(self.annotations.objects_per_image) != self.total_images
                or sum(s.valid_objects or 0 for s in self.splits) != self.annotations.valid_objects
            ):
                raise ValueError("split or per-image object counts disagree")
            for split in self.splits:
                if (
                    split.valid_objects is None
                    or split.class_distribution is None
                    or (
                        sum(c.object_count for c in split.class_distribution) != split.valid_objects
                    )
                ):
                    raise ValueError("split class object counts disagree")
                if split.missing_classes is not None and (
                    not split.class_coverage_complete
                    or not self.annotations.class_mapping_known
                    or split.split == DatasetSplit.UNKNOWN
                    or split.missing_classes
                    != tuple(c.class_id for c in split.class_distribution if not c.object_count)
                ):
                    raise ValueError("missing-class evidence is incomplete or inconsistent")
            overall = {c.class_id: c.proportion for c in self.annotations.class_frequencies}
            for c in self.annotations.class_frequencies:
                expected_warning = c.object_count < self.config.min_class_objects or (
                    c.proportion is not None and c.proportion < self.config.min_class_proportion
                )
                if c.underrepresented != expected_warning:
                    raise ValueError("class warning does not match configured thresholds")
            for split in self.splits:
                if {c.class_id for c in split.class_distribution} != set(overall):
                    raise ValueError("split class IDs disagree with overall classes")
                if len(split.class_distribution) != len(overall):
                    raise ValueError("duplicate split class IDs")
                for c in split.class_distribution:
                    proportion = (
                        c.object_count / split.valid_objects if split.valid_objects else None
                    )
                    difference = (
                        proportion - overall[c.class_id]
                        if (proportion is not None and overall[c.class_id] is not None)
                        else None
                    )
                    if (
                        c.image_count > c.object_count
                        or c.proportion != proportion
                        or c.difference_from_overall != difference
                    ):
                        raise ValueError("split class proportions or counts disagree")
        return self


def resolve_statistics_config(
    config: StatisticsConfig, annotation: AnnotationReport | None, splits: SplitConfig | None
) -> StatisticsConfig:
    image_dir = annotation.config.image_dir if annotation is not None else config.image_dir or "."
    if annotation is not None and config.image_dir is not None and config.image_dir != image_dir:
        raise ValueError("statistics and annotations must use the same image directory")
    if config.splits is not None and splits is not None and config.splits != splits:
        raise ValueError("statistics and duplicate split configurations must agree")
    return StatisticsConfig(
        image_dir=image_dir,
        splits=config.splits or splits or SplitConfig(),
        min_class_objects=config.min_class_objects,
        min_class_proportion=config.min_class_proportion,
    )


def calculate_statistics(
    scan: ScanResult,
    config: StatisticsConfig,
    annotation: AnnotationReport | None = None,
    duplicate_splits: SplitConfig | None = None,
    *,
    root: Path | None = None,
) -> DatasetStatistics:
    config = resolve_statistics_config(config, annotation, duplicate_splits)
    scope_issue = None
    if root is not None:
        from visionaudit.annotations import _AnnotationReadError, _safe_path

        try:
            _safe_path(root, config.image_dir, directory=True)
        except _AnnotationReadError as exc:
            scope_issue = str(exc)
    records = [
        r
        for r in scan.records
        if r.reason != RecordReason.UNSUPPORTED_EXTENSION
        and PurePosixPath(r.relative_path).is_relative_to(config.image_dir)
    ]
    annotation_rows = {r.relative_path: r for r in annotation.images} if annotation else {}
    resolution = Counter()
    split_for = {}
    images = Counter()
    readable = Counter()
    for r in records:
        split = assign_split(r.relative_path, config.splits).split
        split_for[r.relative_path] = split
        images[split] += 1
        if r.status == FileStatus.READABLE:
            readable[split] += 1
            dims = annotation_rows[r.relative_path].dimensions if annotation else r
            if dims is not None and dims.width is not None and dims.height is not None:
                resolution[f"{dims.width}x{dims.height}"] += 1
    relevant_splits = [
        s
        for s in (*KNOWN_SPLITS, DatasetSplit.UNKNOWN)
        if images[s] or (s in KNOWN_SPLITS and getattr(config.splits, s.value))
    ]
    base_splits = tuple(
        SplitStatistics(split=s, images=images[s], readable_images=readable[s])
        for s in relevant_splits
    )
    if annotation is None:
        return DatasetStatistics(
            config=config,
            total_images=len(records),
            readable_images=sum(readable.values()),
            resolution_distribution=dict(sorted(resolution.items())),
            discovery_issue_count=len(scan.discovery_issues),
            scope_issue=scope_issue,
            coverage_complete=scope_issue is None
            and not scan.discovery_issues
            and sum(readable.values()) == len(records),
            splits=base_splits,
        )

    totals = Counter()
    image_counts = Counter()
    split_totals = defaultdict(Counter)
    split_image_counts = defaultdict(Counter)
    per_image = []
    incomplete_splits = set()
    area_bins = {"small_lt_0.01": 0, "medium_0.01_to_lt_0.10": 0, "large_ge_0.10": 0}
    for r in annotation.images:
        count = None if r.status in ("missing", "uninspected") else len(r.objects)
        per_image.append(
            ImageObjectCount(relative_path=r.relative_path, status=r.status, valid_objects=count)
        )
        split = split_for[r.relative_path]
        if r.status not in ("annotated", "background"):
            incomplete_splits.add(split)
        classes = set()
        for obj in r.objects:
            cid = obj.class_id
            totals[cid] += 1
            split_totals[split][cid] += 1
            classes.add(cid)
            area = obj.area_fraction
            # Mathematical bin boundaries can land one ULP below the threshold.
            small = area < 0.01 and not math.isclose(
                area, 0.01, rel_tol=0, abs_tol=8 * math.ulp(0.01)
            )
            medium = area < 0.10 and not math.isclose(
                area, 0.10, rel_tol=0, abs_tol=8 * math.ulp(0.10)
            )
            key = (
                "small_lt_0.01"
                if small
                else "medium_0.01_to_lt_0.10"
                if medium
                else "large_ge_0.10"
            )
            area_bins[key] += 1
        for cid in classes:
            image_counts[cid] += 1
            split_image_counts[split][cid] += 1
    names = {c.class_id: c.name for c in annotation.categories}
    class_ids = sorted(set(totals) | (set(names) if annotation.categories_known else set()))
    total = sum(totals.values())
    frequencies = []
    for cid in class_ids:
        proportion = totals[cid] / total if total else None
        warning = totals[cid] < config.min_class_objects or (
            proportion is not None and proportion < config.min_class_proportion
        )
        frequencies.append(
            ClassFrequency(
                class_id=cid,
                name=names.get(cid),
                object_count=totals[cid],
                image_count=image_counts[cid],
                proportion=proportion,
                underrepresented=warning,
            )
        )
    minority = min((f.object_count for f in frequencies), default=None)
    majority = max((f.object_count for f in frequencies), default=None)
    summary = annotation.summary
    splits = []
    overall = {f.class_id: f.proportion for f in frequencies}
    global_uninspected = (
        bool(scan.discovery_issues)
        or scope_issue is not None
        or any(
            i.kind in {"uninspected", "invalid_record", "skipped_record"}
            and i.image_path not in split_for
            for i in annotation.issues
        )
    )
    for s in relevant_splits:
        class_coverage = (
            not global_uninspected and s not in incomplete_splits and s != DatasetSplit.UNKNOWN
        )
        sub = split_totals[s]
        count = sum(sub.values())
        distribution = []
        for cid in class_ids:
            proportion = sub[cid] / count if count else None
            difference = (
                proportion - overall[cid]
                if proportion is not None and overall[cid] is not None
                else None
            )
            distribution.append(
                SplitClassFrequency(
                    class_id=cid,
                    object_count=sub[cid],
                    image_count=split_image_counts[s][cid],
                    proportion=proportion,
                    difference_from_overall=difference,
                )
            )
        splits.append(
            SplitStatistics(
                split=s,
                images=images[s],
                readable_images=readable[s],
                valid_objects=count,
                class_distribution=tuple(distribution),
                missing_classes=tuple(cid for cid in class_ids if sub[cid] == 0)
                if annotation.categories_known and class_coverage
                else None,
                class_coverage_complete=class_coverage,
            )
        )
    return DatasetStatistics(
        config=config,
        total_images=len(records),
        readable_images=sum(readable.values()),
        resolution_distribution=dict(sorted(resolution.items())),
        discovery_issue_count=len(scan.discovery_issues),
        scope_issue=scope_issue,
        coverage_complete=scope_issue is None
        and not scan.discovery_issues
        and sum(readable.values()) == len(records)
        and summary.coverage_complete,
        splits=tuple(splits),
        annotations=ObjectStatistics(
            annotated_images=summary.annotated_images,
            background_images=summary.background_images,
            missing_annotations=summary.missing_annotations,
            invalid_images=summary.invalid_images,
            partial_images=summary.partial_images,
            uninspected_images=summary.uninspected_images,
            valid_records=summary.valid_records,
            invalid_records=summary.invalid_records,
            skipped_records=summary.skipped_records,
            valid_objects=total,
            coverage_complete=summary.coverage_complete,
            class_mapping_known=annotation.categories_known,
            objects_per_image=tuple(per_image),
            class_frequencies=tuple(frequencies),
            minority_class_count=minority,
            majority_class_count=majority,
            imbalance_ratio=majority / minority if minority and majority is not None else None,
            underrepresented_classes=tuple(f.class_id for f in frequencies if f.underrepresented),
            bbox_area_distribution=area_bins,
        ),
    )
