"""Typed, serializable records shared by the scanner and future auditors."""

from enum import StrEnum
from pathlib import PurePosixPath

from pydantic import (
    BaseModel,
    ConfigDict,
    NonNegativeInt,
    PositiveInt,
    computed_field,
    model_validator,
)


class FileStatus(StrEnum):
    READABLE = "readable"
    UNREADABLE = "unreadable"
    UNSUPPORTED = "unsupported"
    SKIPPED = "skipped"


class RecordReason(StrEnum):
    UNSUPPORTED_EXTENSION = "unsupported_extension"
    UNSUPPORTED_FORMAT = "unsupported_format"
    DECODE_FAILED = "decode_failed"
    PIXEL_LIMIT = "pixel_limit"
    FILE_SIZE_LIMIT = "file_size_limit"
    FILE_CHANGED = "file_changed"
    FILESYSTEM_ERROR = "filesystem_error"


class ImageRecord(BaseModel):
    """An observation for one regular file; paths are dataset-relative."""

    model_config = ConfigDict(frozen=True)

    relative_path: str
    extension: str
    size_bytes: NonNegativeInt | None = None
    format: str | None = None
    width: PositiveInt | None = None
    height: PositiveInt | None = None
    status: FileStatus
    reason: RecordReason | None = None

    @model_validator(mode="after")
    def validate_observation(self) -> "ImageRecord":
        try:
            self.relative_path.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("relative_path must be UTF-8 encodable") from exc
        path = PurePosixPath(self.relative_path)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ValueError("relative_path must identify a dataset-relative file")
        if (self.width is None) != (self.height is None):
            raise ValueError("width and height must be present together")
        reasons = {
            FileStatus.READABLE: {None},
            FileStatus.UNREADABLE: {RecordReason.DECODE_FAILED, RecordReason.FILESYSTEM_ERROR},
            FileStatus.UNSUPPORTED: {
                RecordReason.UNSUPPORTED_EXTENSION,
                RecordReason.UNSUPPORTED_FORMAT,
            },
            FileStatus.SKIPPED: {
                RecordReason.PIXEL_LIMIT,
                RecordReason.FILE_SIZE_LIMIT,
                RecordReason.FILE_CHANGED,
                RecordReason.FILESYSTEM_ERROR,
            },
        }
        if self.reason not in reasons[self.status]:
            raise ValueError("reason must match the file status")
        if self.status == FileStatus.READABLE and (
            self.format is None or self.width is None or self.size_bytes is None
        ):
            raise ValueError("readable files require format, dimensions and size")
        return self

    @computed_field
    @property
    def readable(self) -> bool | None:
        if self.status == FileStatus.READABLE:
            return True
        if self.status == FileStatus.UNREADABLE:
            return False
        return None


class DiscoveryIssue(BaseModel):
    """Skipped non-regular paths or traversal failures, not image observations."""

    model_config = ConfigDict(frozen=True)

    relative_path: str
    reason: str


class ScanSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_files: NonNegativeInt
    image_candidates: NonNegativeInt
    readable: NonNegativeInt
    unreadable: NonNegativeInt
    unsupported: NonNegativeInt
    skipped: NonNegativeInt
    discovery_issues: NonNegativeInt

    @model_validator(mode="after")
    def validate_counts(self) -> "ScanSummary":
        if self.total_files != self.readable + self.unreadable + self.unsupported + self.skipped:
            raise ValueError("file counts must sum to total_files")
        if not self.total_files >= self.image_candidates >= self.readable + self.unreadable:
            raise ValueError("image candidate count is inconsistent")
        return self


class ScanResult(BaseModel):
    """Metadata-only result; counts are derived from records to avoid drift."""

    model_config = ConfigDict(frozen=True)

    records: tuple[ImageRecord, ...]
    discovery_issues: tuple[DiscoveryIssue, ...] = ()

    @computed_field
    @property
    def summary(self) -> ScanSummary:
        counts = {status: 0 for status in FileStatus}
        for record in self.records:
            counts[record.status] += 1
        return ScanSummary(
            total_files=len(self.records),
            image_candidates=sum(
                record.reason != RecordReason.UNSUPPORTED_EXTENSION for record in self.records
            ),
            readable=counts[FileStatus.READABLE],
            unreadable=counts[FileStatus.UNREADABLE],
            unsupported=counts[FileStatus.UNSUPPORTED],
            skipped=counts[FileStatus.SKIPPED],
            discovery_issues=len(self.discovery_issues),
        )
