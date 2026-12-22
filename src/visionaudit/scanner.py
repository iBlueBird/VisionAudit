"""Local, sequential image inspection with resource limits."""

import os
import stat
import struct
import threading
import warnings
import zlib
from collections.abc import Callable
from pathlib import Path

from PIL import Image

from visionaudit.annotation_models import AnnotationConfig, ImageDimensions
from visionaudit.discovery import discover_files, open_no_follow
from visionaudit.duplicate_models import (
    DuplicateConfig,
    DuplicateScanResult,
    ImageHash,
    QualityDuplicateScanResult,
)
from visionaudit.models import DiscoveryIssue, FileStatus, ImageRecord, RecordReason, ScanResult
from visionaudit.quality_models import QualityConfig, QualityImageResult, QualityScanResult
from visionaudit.statistics import StatisticsConfig

SUPPORTED_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".gif"}
)
SUPPORTED_FORMATS = frozenset({"JPEG", "PNG", "BMP", "TIFF", "WEBP", "GIF"})
DEFAULT_MAX_PIXELS = 25_000_000
DEFAULT_MAX_FILE_BYTES = 64 * 1024 * 1024
# catch_warnings mutates process-wide filters on Python 3.11/3.12.
# Prevent two VisionAudit worker threads from restoring each other's state.
_IMAGE_WARNING_LOCK = threading.Lock()


def _open_no_follow(path: str, flags: int) -> int:
    return open_no_follow(path, flags)


def _signature(metadata: os.stat_result) -> tuple[int, int, int, int, int]:
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def inspect_file(
    path: Path, root: Path, max_pixels: int, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
) -> ImageRecord:
    """Inspect a single file without quality analysis (Step 1 compatibility)."""
    return _inspect_file(path, root, max_pixels, max_file_bytes)[0]


def _inspect_file(
    path: Path,
    root: Path,
    max_pixels: int,
    max_file_bytes: int,
    quality: QualityConfig | None = None,
    duplicates: DuplicateConfig | None = None,
    annotations: AnnotationConfig | None = None,
) -> tuple[ImageRecord, QualityImageResult | None, ImageHash | None, ImageDimensions | None]:
    relative_path = path.relative_to(root).as_posix()
    extension = path.suffix.lower()
    size_bytes: int | None = None
    image_format: str | None = None
    width: int | None = None
    height: int | None = None
    quality_result: QualityImageResult | None = None
    hash_result: ImageHash | None = None
    annotation_dimensions: ImageDimensions | None = None

    def record(
        status: FileStatus, reason: RecordReason | None = None
    ) -> tuple[ImageRecord, QualityImageResult | None, ImageHash | None, ImageDimensions | None]:
        observation = ImageRecord(
            relative_path=relative_path,
            extension=extension,
            size_bytes=size_bytes,
            format=image_format,
            width=width,
            height=height,
            status=status,
            reason=reason,
        )
        if status == FileStatus.READABLE:
            return observation, quality_result, hash_result, annotation_dimensions
        return observation, None, None, None

    # Stat without following links; never open unsupported extensions.
    try:
        metadata = path.lstat()
    except OSError:
        if extension not in SUPPORTED_EXTENSIONS:
            return record(FileStatus.UNSUPPORTED, RecordReason.UNSUPPORTED_EXTENSION)
        return record(FileStatus.UNREADABLE, RecordReason.FILESYSTEM_ERROR)

    if not stat.S_ISREG(metadata.st_mode):
        if extension not in SUPPORTED_EXTENSIONS:
            return record(FileStatus.UNSUPPORTED, RecordReason.UNSUPPORTED_EXTENSION)
        return record(FileStatus.SKIPPED, RecordReason.FILE_CHANGED)
    size_bytes = metadata.st_size
    if extension not in SUPPORTED_EXTENSIONS:
        return record(FileStatus.UNSUPPORTED, RecordReason.UNSUPPORTED_EXTENSION)
    # Certain Pillow plugins can read the entire encoded file during Image.open().
    if size_bytes > max_file_bytes:
        return record(FileStatus.SKIPPED, RecordReason.FILE_SIZE_LIMIT)

    try:
        source = open(path, "rb", opener=_open_no_follow)
    except OSError:
        return record(FileStatus.UNREADABLE, RecordReason.FILESYSTEM_ERROR)

    try:
        with source, _IMAGE_WARNING_LOCK, warnings.catch_warnings():
            opened = os.fstat(source.fileno())
            if not stat.S_ISREG(opened.st_mode) or _signature(opened) != _signature(metadata):
                return record(FileStatus.SKIPPED, RecordReason.FILE_CHANGED)
            if opened.st_size > max_file_bytes:
                return record(FileStatus.SKIPPED, RecordReason.FILE_SIZE_LIMIT)

            # Keep Pillow's built-in decompression-bomb protection active.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                image_format = image.format
                width, height = image.size
                if width <= 0 or height <= 0:
                    width = height = None
                    return record(FileStatus.UNREADABLE, RecordReason.DECODE_FAILED)
                if image_format not in SUPPORTED_FORMATS:
                    return record(FileStatus.UNSUPPORTED, RecordReason.UNSUPPORTED_FORMAT)
                if width * height > max_pixels:
                    return record(FileStatus.SKIPPED, RecordReason.PIXEL_LIMIT)
                image.verify()

            # Drop the first image object before constructing another decoder.
            # Use the same open file so a path replacement cannot switch images.
            del image
            source.seek(0)
            with Image.open(source) as image:
                if image.format != image_format or image.size != (width, height):
                    return record(FileStatus.SKIPPED, RecordReason.FILE_CHANGED)
                image.load()
                if annotations is not None:
                    from visionaudit.image_geometry import display_geometry

                    iw, ih = image.size
                    if annotations.coordinate_space == "display":
                        iw, ih, _ = display_geometry(image)
                    annotation_dimensions = ImageDimensions(width=iw, height=ih)
                if quality is not None:
                    # Do not import the quality module in metadata-only mode.
                    from visionaudit.quality import analyze_quality

                    quality_result = analyze_quality(image, relative_path, quality)
                if duplicates is not None:
                    from visionaudit.duplicates import hash_decoded_image

                    hash_result = hash_decoded_image(
                        image, source, relative_path, duplicates, max_file_bytes
                    )

            try:
                latest = path.lstat()
                finished = os.fstat(source.fileno())
            except OSError:
                return record(FileStatus.SKIPPED, RecordReason.FILE_CHANGED)
            if not stat.S_ISREG(latest.st_mode) or any(
                _signature(item) != _signature(opened) for item in (latest, finished)
            ):
                return record(FileStatus.SKIPPED, RecordReason.FILE_CHANGED)

    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return record(FileStatus.SKIPPED, RecordReason.PIXEL_LIMIT)
    except (PermissionError, FileNotFoundError, IsADirectoryError):
        return record(FileStatus.UNREADABLE, RecordReason.FILESYSTEM_ERROR)
    except (
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        OverflowError,
        IndexError,  # Malformed PNGs can lack the expected IDAT tile.
        TypeError,  # Older Pillow represents that missing tile as None.
        struct.error,
        zlib.error,
    ):
        return record(FileStatus.UNREADABLE, RecordReason.DECODE_FAILED)
    return record(FileStatus.READABLE)


def _positive_limit(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def scan_dataset(
    root: Path | str,
    *,
    max_pixels: int = DEFAULT_MAX_PIXELS,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    quality: QualityConfig | None = None,
    duplicates: DuplicateConfig | None = None,
    annotations: AnnotationConfig | None = None,
    statistics: StatisticsConfig | None = None,
    progress: Callable[[str, int], None] | None = None,
) -> ScanResult:
    """Recursively scan a local directory; never mutate or upload its files."""
    _positive_limit("max_pixels", max_pixels)
    _positive_limit("max_file_bytes", max_file_bytes)
    if quality is not None and not isinstance(quality, QualityConfig):
        raise TypeError("quality must be a QualityConfig or None")
    if duplicates is not None and not isinstance(duplicates, DuplicateConfig):
        raise TypeError("duplicates must be a DuplicateConfig or None")
    if annotations is not None and not isinstance(annotations, AnnotationConfig):
        raise TypeError("annotations must be an AnnotationConfig or None")
    if statistics is not None and not isinstance(statistics, StatisticsConfig):
        raise TypeError("statistics must be a StatisticsConfig or None")
    if statistics is not None:
        if annotations is not None and statistics.image_dir not in (None, annotations.image_dir):
            raise ValueError("statistics and annotations must use the same image directory")
        if duplicates is not None and statistics.splits not in (None, duplicates.splits):
            raise ValueError("statistics and duplicate split configurations must agree")
    try:
        dataset = Path(root).expanduser().resolve(strict=True)
    except (RuntimeError, ValueError) as exc:
        # Some Python versions report symlink loops as RuntimeError.
        raise OSError("Dataset root cannot be resolved") from exc
    if not dataset.is_dir():
        raise NotADirectoryError("Dataset root must be a directory")
    issues: list[DiscoveryIssue] = []
    records: list[ImageRecord] = []
    quality_records: list[QualityImageResult] = []
    hashes: list[ImageHash] = []
    dimensions: dict[str, ImageDimensions] = {}
    if progress is not None:
        progress("scanning", 0)
    for path in discover_files(dataset, issues):
        observation, measurement, image_hash, canvas = _inspect_file(
            path, dataset, max_pixels, max_file_bytes, quality, duplicates, annotations
        )
        records.append(observation)
        if measurement is not None:
            quality_records.append(measurement)
        if image_hash is not None:
            hashes.append(image_hash)
        if canvas is not None:
            dimensions[observation.relative_path] = canvas
        if progress is not None:
            progress("scanning", len(records))
    base = ScanResult(records=tuple(records), discovery_issues=tuple(issues))
    result: ScanResult = base
    analysis = None
    if duplicates is not None:
        from visionaudit.duplicates import analyze_duplicates

        if progress is not None:
            progress("duplicates", len(records))
        analysis = analyze_duplicates(
            tuple(hashes),
            duplicates,
            excluded_candidates=base.summary.image_candidates - len(hashes),
            discovery_issue_count=len(base.discovery_issues),
        )
        if quality is not None:
            result = QualityDuplicateScanResult(
                records=base.records,
                discovery_issues=base.discovery_issues,
                quality_config=quality,
                quality_records=tuple(quality_records),
                duplicates=analysis,
            )
        else:
            result = DuplicateScanResult(
                records=base.records, discovery_issues=base.discovery_issues, duplicates=analysis
            )
    elif quality is not None:
        result = QualityScanResult(
            records=base.records,
            discovery_issues=base.discovery_issues,
            quality_config=quality,
            quality_records=tuple(quality_records),
        )
    if annotations is None and statistics is None:
        return result

    from visionaudit.annotations import validate_annotations
    from visionaudit.extended_models import (
        DuplicateExtendedScanResult,
        ExtendedScanResult,
        QualityDuplicateExtendedScanResult,
        QualityExtendedScanResult,
    )
    from visionaudit.statistics import calculate_statistics

    if annotations is not None and progress is not None:
        progress("annotations", len(records))
    annotation_report = (
        validate_annotations(dataset, base, annotations, dimensions) if annotations else None
    )
    if statistics is not None and progress is not None:
        progress("statistics", len(records))
    statistics_report = (
        calculate_statistics(
            base,
            statistics,
            annotation_report,
            duplicates.splits if duplicates is not None else None,
            root=dataset,
        )
        if statistics is not None
        else None
    )
    fields = dict(
        records=base.records,
        discovery_issues=base.discovery_issues,
        annotations=annotation_report,
        statistics=statistics_report,
    )
    if quality is not None:
        fields.update(quality_config=quality, quality_records=tuple(quality_records))
    if analysis is not None:
        fields.update(duplicates=analysis)
    if quality is not None and analysis is not None:
        return QualityDuplicateExtendedScanResult(**fields)
    if quality is not None:
        return QualityExtendedScanResult(**fields)
    if analysis is not None:
        return DuplicateExtendedScanResult(**fields)
    return ExtendedScanResult(**fields)
