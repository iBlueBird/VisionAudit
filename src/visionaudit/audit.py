"""Shared local audit configuration and versioned, validated report envelope."""

from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny, model_validator
from pydantic_core import to_jsonable_python

from visionaudit.annotation_models import AnnotationConfig
from visionaudit.duplicate_models import (
    DuplicateConfig,
    DuplicateScanResult,
    QualityDuplicateScanResult,
    SplitConfig,
)
from visionaudit.extended_models import (
    DuplicateExtendedScanResult,
    ExtendedScanResult,
    QualityDuplicateExtendedScanResult,
    QualityExtendedScanResult,
)
from visionaudit.models import FileStatus, RecordReason, ScanResult
from visionaudit.quality_models import QualityConfig, QualityScanResult
from visionaudit.scanner import DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_PIXELS, scan_dataset
from visionaudit.statistics import StatisticsConfig

Positive = Annotated[int, Field(strict=True, gt=0)]
Coverage = Literal["disabled", "complete", "incomplete"]


class AuditConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    max_pixels: Positive = DEFAULT_MAX_PIXELS
    max_file_bytes: Positive = DEFAULT_MAX_FILE_BYTES
    quality: QualityConfig | None = None
    duplicates: DuplicateConfig | None = None
    annotations: AnnotationConfig | None = None
    statistics: StatisticsConfig | None = None

    @model_validator(mode="after")
    def check_scopes(self):
        if self.statistics:
            if self.annotations and self.statistics.image_dir not in (
                None,
                self.annotations.image_dir,
            ):
                raise ValueError("statistics and annotations must use the same image directory")
            if self.duplicates and self.statistics.splits not in (None, self.duplicates.splits):
                raise ValueError("statistics and duplicate split configurations must agree")
        return self


def result_type(config: AuditConfig) -> type[ScanResult]:
    extended = config.annotations is not None or config.statistics is not None
    if config.quality and config.duplicates:
        return QualityDuplicateExtendedScanResult if extended else QualityDuplicateScanResult
    if config.quality:
        return QualityExtendedScanResult if extended else QualityScanResult
    if config.duplicates:
        return DuplicateExtendedScanResult if extended else DuplicateScanResult
    return ExtendedScanResult if extended else ScanResult


def coverage(result: ScanResult) -> dict[str, Coverage]:
    def state(complete: bool) -> Coverage:
        return "complete" if complete else "incomplete"

    answer: dict[str, Coverage] = dict.fromkeys(
        ("quality", "duplicates", "leakage", "annotations", "statistics"), "disabled"
    )
    answer["integrity"] = state(
        not result.discovery_issues
        and not result.summary.skipped
        and not any(r.reason == RecordReason.FILESYSTEM_ERROR for r in result.records)
    )
    if isinstance(result, QualityScanResult):
        q = result.quality_summary
        answer["quality"] = state(not (q.failed or q.not_analyzed or result.discovery_issues))
    if isinstance(result, DuplicateScanResult):
        d = result.duplicates
        answer["duplicates"] = state(d.summary.analysis_complete)
        if d.config.leakage:
            answer["leakage"] = state(bool(d.summary.leakage_complete))
    if isinstance(result, ExtendedScanResult):
        if result.annotations:
            answer["annotations"] = state(result.annotations.summary.coverage_complete)
        if result.statistics:
            answer["statistics"] = state(result.statistics.coverage_complete)
    return answer


class AuditReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    schema_version: Literal["1.0"] = "1.0"
    visionaudit_version: str
    config: AuditConfig
    result: SerializeAsAny[
        QualityDuplicateExtendedScanResult
        | QualityExtendedScanResult
        | DuplicateExtendedScanResult
        | ExtendedScanResult
        | QualityDuplicateScanResult
        | QualityScanResult
        | DuplicateScanResult
        | ScanResult
    ]
    coverage: dict[str, Coverage]
    limitations: tuple[str, ...] = (
        "Local stable directory snapshots only; no semantic or clinical validation.",
        "Quality and near-duplicate findings are heuristics, not removal recommendations.",
        "Counts describe observed evidence; incomplete coverage is not proof of absence.",
    )

    @model_validator(mode="before")
    @classmethod
    def rehydrate(cls, data):
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = dict(data)
            config = AuditConfig.model_validate(data.get("config"))
            parsed = result_type(config).model_validate(data["result"])
            if parsed.model_dump(mode="json") != to_jsonable_python(data["result"]):
                raise ValueError("report evidence or derived fields do not match canonical result")
            data["result"] = parsed
        return data

    @model_validator(mode="after")
    def validate_evidence(self):
        if type(self.result) is not result_type(self.config):
            raise ValueError("audit result type disagrees with enabled modules")
        paths = [record.relative_path for record in self.result.records]
        if len(paths) != len(set(paths)):
            raise ValueError("duplicate inventory paths in report")
        for record in self.result.records:
            if record.status == FileStatus.READABLE and (
                record.size_bytes > self.config.max_file_bytes
                or record.width * record.height > self.config.max_pixels
            ):
                raise ValueError("readable image exceeds declared scan limits")
        if self.coverage != coverage(self.result):
            raise ValueError("coverage disagrees with result")
        if isinstance(self.result, QualityScanResult):
            if self.result.quality_config != self.config.quality:
                raise ValueError("quality configuration mismatch")
        if isinstance(self.result, DuplicateScanResult):
            if self.result.duplicates.config != self.config.duplicates:
                raise ValueError("duplicate configuration mismatch")
        if isinstance(self.result, ExtendedScanResult):
            actual = self.result.annotations
            if (actual.config if actual else None) != self.config.annotations:
                raise ValueError("annotation configuration mismatch")
            if (self.result.statistics is None) != (self.config.statistics is None):
                raise ValueError("statistics configuration mismatch")
            if self.result.statistics and self.config.statistics:
                declared = self.config.statistics
                actual = self.result.statistics.config
                if (
                    actual.image_dir
                    != (
                        self.config.annotations.image_dir
                        if self.config.annotations
                        else declared.image_dir or "."
                    )
                    or actual.splits
                    != (
                        declared.splits
                        or (
                            self.config.duplicates.splits
                            if self.config.duplicates
                            else SplitConfig()
                        )
                    )
                    or actual.min_class_objects != declared.min_class_objects
                    or actual.min_class_proportion != declared.min_class_proportion
                ):
                    raise ValueError("statistics configuration mismatch")
        return self


def run_audit(
    root: Path | str, config: AuditConfig, *, progress: Callable[[str, int], None] | None = None
) -> AuditReport:
    result = scan_dataset(
        root,
        progress=progress,
        **{name: getattr(config, name) for name in AuditConfig.model_fields},
    )
    if progress is not None:
        progress("finalizing", len(result.records))
    return make_report(config, result)


def make_report(config: AuditConfig, result: ScanResult) -> AuditReport:
    return AuditReport(
        visionaudit_version=version("visionaudit"),
        config=config,
        result=result,
        coverage=coverage(result),
    )
