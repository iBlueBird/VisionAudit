"""Typed object detection annotation configuration, findings and coverage."""

from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    NonNegativeInt,
    computed_field,
    field_validator,
    model_validator,
)

AnnotationFormat = Literal["yolo", "coco"]
CoordinateSpace = Literal["decoded", "display"]
ImageState = Literal["annotated", "background", "invalid", "partial", "missing", "uninspected"]
StrictID = Annotated[int, Field(ge=0, strict=True)]
StrictPositive = Annotated[int, Field(gt=0, strict=True)]


def relative_path(value: str, *, allow_root: bool = False) -> str:
    """Validate a dataset-relative POSIX path; never resolve untrusted references."""
    path = PurePosixPath(value)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("path must be UTF-8 encodable") from exc
    if (
        not value
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in value
        or chr(0) in value
        or PureWindowsPath(value).drive
        or "://" in value
        or (not allow_root and not path.parts)
    ):
        raise ValueError("path must be safely relative to the dataset")
    return path.as_posix()


class AnnotationConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: AnnotationFormat
    image_dir: str = "images"
    label_dir: str = "labels"
    annotation_file: str = "annotations.json"
    class_file: str | None = None
    max_annotation_bytes: Annotated[int, Field(gt=0, strict=True)] = 16 * 1024 * 1024
    coordinate_space: CoordinateSpace = "decoded"

    @field_validator("image_dir", "label_dir")
    @classmethod
    def validate_directory(cls, value: str) -> str:
        return relative_path(value, allow_root=True)

    @field_validator("annotation_file", "class_file")
    @classmethod
    def validate_file(cls, value: str | None) -> str | None:
        return relative_path(value) if value is not None else None

    @model_validator(mode="after")
    def validate_format(self) -> "AnnotationConfig":
        if self.format == "coco" and self.class_file is not None:
            raise ValueError("COCO class mapping comes from its categories")
        return self


class ImageDimensions(BaseModel):
    model_config = ConfigDict(frozen=True)

    width: StrictPositive
    height: StrictPositive


class Category(BaseModel):
    model_config = ConfigDict(frozen=True)

    class_id: StrictID
    name: str

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("category name must not be blank")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("category name must be UTF-8 encodable") from exc
        return value


class ObjectRecord(BaseModel):
    """Compact validated detection metadata; box area is normalized to the canvas."""

    model_config = ConfigDict(frozen=True)

    class_id: StrictID
    record_index: StrictPositive
    area_fraction: Annotated[FiniteFloat, Field(gt=0, le=1)]


class AnnotationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    kind: Literal["invalid_record", "skipped_record", "uninspected", "issue"]
    annotation_path: str
    image_path: str | None = None
    record_index: StrictPositive | None = None

    @model_validator(mode="after")
    def validate_record_index(self) -> "AnnotationIssue":
        if self.kind in ("invalid_record", "skipped_record") and self.record_index is None:
            raise ValueError("record-level issues require a record index")
        return self


class AnnotationImageResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    relative_path: str
    annotation_path: str | None = None
    dimensions: ImageDimensions | None = None
    status: ImageState
    objects: tuple[ObjectRecord, ...] = ()
    invalid_records: NonNegativeInt = 0
    skipped_records: NonNegativeInt = 0

    @model_validator(mode="after")
    def validate_state(self) -> "AnnotationImageResult":
        if self.status in ("annotated", "invalid", "partial", "background") and (
            self.dimensions is None or self.annotation_path is None
        ):
            raise ValueError("inspected annotations require an image canvas and annotation path")
        if self.status == "missing" and (self.invalid_records or self.skipped_records):
            raise ValueError("missing annotations cannot have inspected record counts")
        if self.status in ("missing", "uninspected", "background") and self.objects:
            raise ValueError(
                "uninspected, missing or background images cannot contain valid objects"
            )
        if self.status == "invalid" and not self.invalid_records:
            raise ValueError("invalid images require invalid records")
        if self.status == "partial" and (not self.skipped_records or self.invalid_records):
            raise ValueError("partial images require skipped, but no invalid, records")
        if self.status == "background" and (self.invalid_records or self.skipped_records):
            raise ValueError("background requires a fully inspected empty annotation")
        if self.status == "annotated" and (
            not self.objects or self.invalid_records or self.skipped_records
        ):
            raise ValueError("annotated requires valid objects without invalid or skipped records")
        return self


class AnnotationSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    image_candidates: NonNegativeInt
    annotated_images: NonNegativeInt
    background_images: NonNegativeInt
    missing_annotations: NonNegativeInt
    invalid_images: NonNegativeInt
    partial_images: NonNegativeInt
    uninspected_images: NonNegativeInt
    valid_records: NonNegativeInt
    invalid_records: NonNegativeInt
    skipped_records: NonNegativeInt
    issues: NonNegativeInt
    coverage_complete: bool


class AnnotationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    config: AnnotationConfig
    categories: tuple[Category, ...] = ()
    categories_known: bool = False
    images: tuple[AnnotationImageResult, ...]
    issues: tuple[AnnotationIssue, ...]
    discovery_issue_count: NonNegativeInt = 0

    @model_validator(mode="after")
    def validate_unique(self) -> "AnnotationReport":
        paths = [r.relative_path for r in self.images]
        if paths != sorted(set(paths)):
            raise ValueError("annotation image records require unique ordered paths")
        ids = [c.class_id for c in self.categories]
        if ids != sorted(set(ids)):
            raise ValueError("categories require unique ordered IDs")
        indexed = {r.relative_path: r for r in self.images}
        invalid_counts = {}
        skipped_counts = {}
        record_keys = set()
        for issue in self.issues:
            if issue.kind in ("invalid_record", "skipped_record"):
                key = (issue.annotation_path, issue.record_index)
                if key in record_keys:
                    raise ValueError("annotation record counted more than once")
                record_keys.add(key)
            if issue.image_path in indexed:
                counts = (
                    invalid_counts
                    if issue.kind == "invalid_record"
                    else (skipped_counts if issue.kind == "skipped_record" else None)
                )
                if counts is not None:
                    counts[issue.image_path] = counts.get(issue.image_path, 0) + 1
        known = set(ids)
        for image in self.images:
            if image.invalid_records != invalid_counts.get(
                image.relative_path, 0
            ) or image.skipped_records != skipped_counts.get(image.relative_path, 0):
                raise ValueError("annotation issue and image record counts disagree")
            indexes = [o.record_index for o in image.objects]
            if len(indexes) != len(set(indexes)):
                raise ValueError("object records must have distinct indices")
            for obj in image.objects:
                key = (image.annotation_path, obj.record_index)
                if key in record_keys:
                    raise ValueError("annotation record counted more than once")
                record_keys.add(key)
            if (self.categories_known or self.config.format == "coco") and any(
                o.class_id not in known for o in image.objects
            ):
                raise ValueError("valid objects must reference known classes")
        return self

    @computed_field
    @property
    def summary(self) -> AnnotationSummary:
        invalid = sum(issue.kind == "invalid_record" for issue in self.issues)
        skipped = sum(issue.kind == "skipped_record" for issue in self.issues)
        missing = sum(r.status == "missing" for r in self.images)
        uninspected = sum(r.status == "uninspected" for r in self.images)
        return AnnotationSummary(
            image_candidates=len(self.images),
            annotated_images=sum(bool(r.objects) for r in self.images),
            background_images=sum(r.status == "background" for r in self.images),
            missing_annotations=missing,
            invalid_images=sum(r.status == "invalid" for r in self.images),
            partial_images=sum(r.status == "partial" for r in self.images),
            uninspected_images=uninspected,
            valid_records=sum(len(r.objects) for r in self.images),
            invalid_records=invalid,
            skipped_records=skipped,
            issues=len(self.issues),
            coverage_complete=(
                not missing
                and not uninspected
                and not skipped
                and not self.discovery_issue_count
                and not any(i.kind == "uninspected" for i in self.issues)
            ),
        )
