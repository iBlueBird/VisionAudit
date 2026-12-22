"""Validated models for opt-in image quality measurements and heuristic warnings."""

from collections import Counter
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    NonNegativeInt,
    computed_field,
    model_validator,
)

from visionaudit.models import FileStatus, ScanResult

NonNegativeFinite = Annotated[FiniteFloat, Field(ge=0, strict=True)]
PositiveFinite = Annotated[FiniteFloat, Field(gt=0, strict=True)]
GrayIntensity = Annotated[FiniteFloat, Field(ge=0, le=255, strict=True)]
GrayContrast = Annotated[FiniteFloat, Field(ge=0, le=127.5, strict=True)]
StrictPositiveInt = Annotated[int, Field(gt=0, strict=True)]


class QualityConfig(BaseModel):
    """Heuristic thresholds applied to first-frame 8-bit grayscale measurements."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    blur_threshold: NonNegativeFinite = 100.0
    dark_threshold: GrayIntensity = 40.0
    bright_threshold: GrayIntensity = 215.0
    contrast_threshold: GrayContrast = 20.0
    min_width: StrictPositiveInt = 64
    min_height: StrictPositiveInt = 64
    min_aspect_ratio: PositiveFinite | None = None
    max_aspect_ratio: PositiveFinite | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> "QualityConfig":
        if self.dark_threshold >= self.bright_threshold:
            raise ValueError("dark_threshold must be below bright_threshold")
        if (
            self.min_aspect_ratio is not None
            and self.max_aspect_ratio is not None
            and self.min_aspect_ratio > self.max_aspect_ratio
        ):
            raise ValueError("min_aspect_ratio must not exceed max_aspect_ratio")
        return self


class QualityMeasurements(BaseModel):
    """Measurements are not a universal quality score."""

    model_config = ConfigDict(frozen=True)

    width: StrictPositiveInt
    height: StrictPositiveInt
    exif_orientation: Literal[1, 2, 3, 4, 5, 6, 7, 8] | None = None
    blur_variance: NonNegativeFinite
    brightness_mean: GrayIntensity
    contrast_stddev: GrayContrast

    @computed_field
    @property
    def pixel_count(self) -> int:
        return self.width * self.height

    @computed_field
    @property
    def aspect_ratio(self) -> float:
        return self.width / self.height


class QualityIssueCode(StrEnum):
    POTENTIAL_BLUR = "potential_blur"
    DARK_IMAGE = "dark_image"
    BRIGHT_IMAGE = "bright_image"
    LOW_CONTRAST = "low_contrast"
    WIDTH_BELOW_MIN = "width_below_min"
    HEIGHT_BELOW_MIN = "height_below_min"
    ASPECT_RATIO_BELOW_MIN = "aspect_ratio_below_min"
    ASPECT_RATIO_ABOVE_MAX = "aspect_ratio_above_max"


class QualityIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: QualityIssueCode
    measured: NonNegativeFinite
    threshold: NonNegativeFinite
    comparison: Literal["below", "above"]
    severity: Literal["warning"] = "warning"

    @model_validator(mode="after")
    def validate_comparison(self) -> "QualityIssue":
        if self.comparison == "below" and not self.measured < self.threshold:
            raise ValueError("measured value is not below the threshold")
        if self.comparison == "above" and not self.measured > self.threshold:
            raise ValueError("measured value is not above the threshold")
        return self


class QualityImageResult(BaseModel):
    """An attempted quality analysis for one successfully decoded image."""

    model_config = ConfigDict(frozen=True)

    relative_path: str
    status: Literal["analyzed", "failed"]
    measurements: QualityMeasurements | None = None
    issues: tuple[QualityIssue, ...] = ()
    error: Literal["analysis_failed", "resource_limit", "nonfinite_pixels"] | None = None

    @model_validator(mode="after")
    def validate_status(self) -> "QualityImageResult":
        if self.status == "analyzed" and (self.measurements is None or self.error is not None):
            raise ValueError("analyzed results require measurements and no error")
        if self.status == "failed" and (
            self.measurements is not None or self.issues or self.error is None
        ):
            raise ValueError("failed results require an error and no measurements or warnings")
        return self


class QualitySummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    analyzed: NonNegativeInt
    failed: NonNegativeInt
    not_analyzed: NonNegativeInt
    images_with_warnings: NonNegativeInt
    warning_count: NonNegativeInt
    issue_counts: dict[QualityIssueCode, NonNegativeInt]


class QualityScanResult(ScanResult):
    """Only opt-in reports expose additional quality fields."""

    quality_config: QualityConfig
    quality_records: tuple[QualityImageResult, ...]

    @model_validator(mode="after")
    def validate_quality_records(self) -> "QualityScanResult":
        valid_paths = {r.relative_path for r in self.records if r.status == FileStatus.READABLE}
        paths = [r.relative_path for r in self.quality_records]
        if len(paths) != len(set(paths)) or set(paths) != valid_paths:
            raise ValueError("quality records must correspond to readable images exactly once")
        return self

    @computed_field
    @property
    def quality_summary(self) -> QualitySummary:
        analyzed = sum(r.status == "analyzed" for r in self.quality_records)
        counts = Counter(issue.code for r in self.quality_records for issue in r.issues)
        return QualitySummary(
            analyzed=analyzed,
            failed=len(self.quality_records) - analyzed,
            not_analyzed=self.summary.image_candidates - len(self.quality_records),
            images_with_warnings=sum(bool(r.issues) for r in self.quality_records),
            warning_count=sum(counts.values()),
            issue_counts=dict(counts),
        )
