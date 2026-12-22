"""Local YOLO and COCO axis-aligned detection annotation validation."""

import json
import math
import os
import re
import stat
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from visionaudit.annotation_models import (
    AnnotationConfig,
    AnnotationImageResult,
    AnnotationIssue,
    AnnotationReport,
    Category,
    ImageDimensions,
    ImageState,
    ObjectRecord,
    relative_path,
)
from visionaudit.models import FileStatus, RecordReason, ScanResult

_EPS = 8 * math.ulp(1.0)


class _AnnotationReadError(Exception):
    pass


def _signature(meta: os.stat_result) -> tuple[int, int, int, int, int]:
    return meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns, meta.st_ctime_ns


def _safe_path(root: Path, relative: str, *, directory: bool = False) -> Path:
    try:
        safe = PurePosixPath(relative_path(relative, allow_root=directory))
    except ValueError as exc:
        raise _AnnotationReadError("unsafe_path") from exc
    path = root
    for i, part in enumerate(safe.parts):
        path = path / part
        try:
            meta = path.lstat()
        except FileNotFoundError as exc:
            raise _AnnotationReadError("missing_file") from exc
        except OSError as exc:
            raise _AnnotationReadError("inaccessible_file") from exc
        if stat.S_ISLNK(meta.st_mode):
            raise _AnnotationReadError("unsafe_symlink")
        need_dir = i < len(safe.parts) - 1 or directory
        if (need_dir and not stat.S_ISDIR(meta.st_mode)) or (
            not need_dir and not stat.S_ISREG(meta.st_mode)
        ):
            raise _AnnotationReadError("non_regular_path")
    return path


def _read_text(root: Path, relative: str, limit: int) -> str:
    path = _safe_path(root, relative)
    try:
        meta = path.lstat()
        if not stat.S_ISREG(meta.st_mode):
            raise _AnnotationReadError("non_regular_path")
        if meta.st_size > limit:
            raise _AnnotationReadError("annotation_size_limit")
        flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with open(path, "rb", opener=lambda p, f: os.open(p, f | flags)) as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or _signature(opened) != _signature(meta):
                raise _AnnotationReadError("file_changed")
            data = stream.read(min(limit + 1, opened.st_size + 1))
            if len(data) > limit:
                raise _AnnotationReadError("annotation_size_limit")
            latest = _safe_path(root, relative).lstat()
            if (
                len(data) != opened.st_size
                or _signature(latest) != _signature(opened)
                or (_signature(os.fstat(stream.fileno())) != _signature(opened))
            ):
                raise _AnnotationReadError("file_changed")
        return data.decode("utf-8-sig")
    except MemoryError as exc:
        raise _AnnotationReadError("annotation_resource_limit") from exc
    except UnicodeDecodeError as exc:
        raise _AnnotationReadError("invalid_utf8") from exc
    except OSError as exc:
        raise _AnnotationReadError("inaccessible_file") from exc


@dataclass
class _Image:
    relative_path: str
    dimensions: ImageDimensions | None
    annotation_path: str | None = None
    inspected: bool = False
    missing: bool = False
    objects: list[ObjectRecord] = field(default_factory=list)
    invalid: int = 0
    skipped: int = 0

    def finish(self) -> AnnotationImageResult:
        status: ImageState
        if self.missing:
            status = "missing"
        elif not self.inspected:
            status = "uninspected"
        elif self.invalid:
            status = "invalid"
        elif self.skipped:
            status = "partial"
        elif self.objects:
            status = "annotated"
        else:
            status = "background"
        return AnnotationImageResult(
            relative_path=self.relative_path,
            annotation_path=self.annotation_path,
            dimensions=self.dimensions,
            status=status,
            objects=tuple(self.objects),
            invalid_records=self.invalid,
            skipped_records=self.skipped,
        )


class _Validator:
    def __init__(
        self,
        root: Path,
        scan: ScanResult,
        config: AnnotationConfig,
        dimensions: dict[str, ImageDimensions],
    ) -> None:
        self.root, self.scan, self.config = root, scan, config
        self.images: dict[str, _Image] = {}
        for record in scan.records:
            if record.reason == RecordReason.UNSUPPORTED_EXTENSION:
                continue
            if PurePosixPath(record.relative_path).is_relative_to(config.image_dir):
                self.images[record.relative_path] = _Image(
                    record.relative_path,
                    dimensions.get(record.relative_path)
                    if record.status == FileStatus.READABLE
                    else None,
                )
        self.issues: list[AnnotationIssue] = []
        self.categories: dict[int, str] = {}
        self.categories_known = False
        try:
            _safe_path(root, config.image_dir, directory=True)
        except _AnnotationReadError as exc:
            self.issue("image_directory_" + str(exc), "uninspected", config.image_dir)

    def issue(
        self,
        code: str,
        kind: str,
        path: str,
        image: _Image | None = None,
        index: int | None = None,
        referenced_path: str | None = None,
    ) -> None:
        self.issues.append(
            AnnotationIssue(
                code=code,
                kind=kind,
                annotation_path=path,
                image_path=image.relative_path if image else referenced_path,
                record_index=index,
            )
        )
        if image is not None:
            if kind == "invalid_record":
                image.invalid += 1
            elif kind == "skipped_record":
                image.skipped += 1

    def load_yolo_classes(self) -> None:
        if self.config.class_file is None:
            return
        path = self.config.class_file
        try:
            names = _read_text(self.root, path, self.config.max_annotation_bytes).splitlines()
        except _AnnotationReadError as exc:
            self.issue("class_" + str(exc), "uninspected", path)
            return
        if any(not name.strip() for name in names):
            self.issue("malformed_class_mapping", "uninspected", path)
            return
        self.categories = {i: name.strip() for i, name in enumerate(names)}
        self.categories_known = True

    def yolo(self) -> None:
        self.load_yolo_classes()
        labels: dict[str, list[str]] = defaultdict(list)
        for record in self.scan.records:
            path = PurePosixPath(record.relative_path)
            if (
                path.suffix.lower() == ".txt"
                and path.is_relative_to(self.config.label_dir)
                and record.relative_path != self.config.class_file
            ):
                stem = path.relative_to(self.config.label_dir).with_suffix("").as_posix()
                labels[stem].append(record.relative_path)
        by_stem: dict[str, list[_Image]] = defaultdict(list)
        for path, image in self.images.items():
            stem = PurePosixPath(path).relative_to(self.config.image_dir).with_suffix("").as_posix()
            by_stem[stem].append(image)
        for stem, paths in sorted(labels.items()):
            if stem not in by_stem:
                for path in paths:
                    self.issue("orphan_annotation", "uninspected", path)
        for stem, images in sorted(by_stem.items()):
            candidates = sorted(labels.get(stem, []))
            expected = (PurePosixPath(self.config.label_dir) / (stem + ".txt")).as_posix()
            if len(images) > 1 or len(candidates) > 1:
                for image in images:
                    self.issue("ambiguous_image_or_label_stem", "uninspected", expected, image)
                continue
            image = images[0]
            image.annotation_path = candidates[0] if candidates else expected
            if not candidates:
                # Check the expected path directly to distinguish missing labels
                # from symlinks/nonregular entries omitted by the scanner.
                try:
                    _safe_path(self.root, expected)
                except _AnnotationReadError as exc:
                    if str(exc) == "missing_file":
                        image.missing = True
                        self.issue("missing_annotation", "issue", expected, image)
                    else:
                        self.issue(str(exc), "uninspected", expected, image)
                else:
                    self.issue("annotation_not_in_inventory", "uninspected", expected, image)
                continue
            path = candidates[0]
            if image.dimensions is None:
                self.issue("image_unreadable", "uninspected", path, image)
                continue
            try:
                text = _read_text(self.root, path, self.config.max_annotation_bytes)
            except _AnnotationReadError as exc:
                self.issue(str(exc), "uninspected", path, image)
                continue
            image.inspected = True
            seen = set()
            for index, line in enumerate(text.splitlines(), 1):
                fields = line.split()
                if not fields:
                    continue
                if len(fields) > 5:
                    try:
                        numeric = all(math.isfinite(float(v)) for v in fields)
                    except ValueError:
                        numeric = False
                    if numeric:
                        self.issue(
                            "unsupported_annotation_fields", "skipped_record", path, image, index
                        )
                    else:
                        self.issue(
                            "malformed_annotation_line", "invalid_record", path, image, index
                        )
                    continue
                if len(fields) != 5:
                    self.issue("malformed_annotation_line", "invalid_record", path, image, index)
                    continue
                try:
                    if not re.fullmatch(r"[+-]?[0-9]+", fields[0]):
                        raise ValueError
                    class_id = int(fields[0])
                except ValueError:
                    self.issue("invalid_class_id", "invalid_record", path, image, index)
                    continue
                if class_id < 0 or (self.categories_known and class_id not in self.categories):
                    self.issue(
                        "unknown_class_id" if class_id >= 0 else "invalid_class_id",
                        "invalid_record",
                        path,
                        image,
                        index,
                    )
                    continue
                try:
                    if any("_" in v for v in fields[1:]):
                        raise ValueError
                    cx, cy, w, h = map(float, fields[1:])
                except (ValueError, OverflowError):
                    self.issue("nonnumeric_bbox", "invalid_record", path, image, index)
                    continue
                if not all(math.isfinite(v) for v in (cx, cy, w, h)):
                    self.issue("nonfinite_bbox", "invalid_record", path, image, index)
                    continue
                if w <= 0 or h <= 0:
                    self.issue("nonpositive_bbox", "invalid_record", path, image, index)
                    continue
                if not (0 < cx < 1 and 0 < cy < 1 and w <= 1 and h <= 1) or (
                    (cx < w / 2 and not math.isclose(cx, w / 2, rel_tol=_EPS))
                    or (cy < h / 2 and not math.isclose(cy, h / 2, rel_tol=_EPS))
                    or max(cx + w / 2, cy + h / 2) > 1 + _EPS
                ):
                    self.issue("bbox_out_of_bounds", "invalid_record", path, image, index)
                    continue
                key = (class_id, cx, cy, w, h)
                if key in seen:
                    self.issue("repeated_annotation", "invalid_record", path, image, index)
                    continue
                if w * h <= 0:
                    self.issue("unrepresentable_bbox_area", "invalid_record", path, image, index)
                    continue
                seen.add(key)
                image.objects.append(
                    ObjectRecord(class_id=class_id, record_index=index, area_fraction=w * h)
                )

    def coco(self) -> None:
        path = self.config.annotation_file
        try:
            document = json.loads(
                _read_text(self.root, path, self.config.max_annotation_bytes),
                object_pairs_hook=_unique_keys,
            )
        except _AnnotationReadError as exc:
            self.issue(str(exc), "uninspected", path)
            return
        except MemoryError:
            self.issue("annotation_resource_limit", "uninspected", path)
            return
        except (ValueError, RecursionError):
            self.issue("malformed_json", "uninspected", path)
            return
        if not isinstance(document, dict) or any(
            not isinstance(document.get(key), list)
            for key in ("images", "annotations", "categories")
        ):
            self.issue("invalid_coco_required_fields", "uninspected", path)
            return

        categories = document["categories"]
        category_counts = _id_counts(categories)
        self.categories_known = True
        for i, category in enumerate(categories, 1):
            if (
                not isinstance(category, dict)
                or not _nonnegative_id(category.get("id"))
                or (not _valid_category_name(category.get("name")))
            ):
                self.issue("invalid_category", "uninspected", path, index=i)
                self.categories_known = False
                continue
            cid = category["id"]
            if category_counts[cid] > 1:
                self.issue("duplicate_category_id", "uninspected", path, index=i)
                self.categories_known = False
                continue
            self.categories[cid] = category["name"]

        image_rows = document["images"]
        image_counts = _id_counts(image_rows)
        mapped_names = {}
        for i, row in enumerate(image_rows, 1):
            if isinstance(row, dict) and isinstance(row.get("file_name"), str):
                try:
                    name = relative_path(row["file_name"])
                    mapped_names[i] = (PurePosixPath(self.config.image_dir) / name).as_posix()
                except ValueError:
                    pass
        name_counts = Counter(mapped_names.values())
        images_by_id: dict[int, _Image | None] = {}
        referenced = set(mapped_names.values())
        for image_path in referenced:
            if image_path in self.images:
                self.images[image_path].annotation_path = path
        for i, row in enumerate(image_rows, 1):
            image = self.images.get(mapped_names.get(i, ""))
            if not isinstance(row, dict) or not _nonnegative_id(row.get("id")):
                self.issue("invalid_image_id", "uninspected", path, image, i)
                continue
            iid = row["id"]
            if image_counts[iid] > 1:
                self.issue("duplicate_image_id", "uninspected", path, image, i)
                continue
            images_by_id[iid] = None
            if i not in mapped_names:
                self.issue("unsafe_or_invalid_image_path", "uninspected", path, image, i)
                continue
            if name_counts[mapped_names[i]] > 1:
                self.issue("ambiguous_image_reference", "uninspected", path, image, i)
                continue
            if image is None:
                self.issue(
                    "missing_image_file",
                    "uninspected",
                    path,
                    index=i,
                    referenced_path=mapped_names[i],
                )
                continue
            images_by_id[iid] = image
            if image.dimensions is None:
                self.issue("image_unreadable", "uninspected", path, image, i)
                continue
            if not _positive_id(row.get("width")) or not _positive_id(row.get("height")):
                self.issue("invalid_image_dimensions", "uninspected", path, image, i)
                continue
            if (row["width"], row["height"]) != (image.dimensions.width, image.dimensions.height):
                self.issue("image_dimension_mismatch", "uninspected", path, image, i)
                continue
            image.inspected = True
        for image_path, image in self.images.items():
            if image_path not in referenced:
                image.annotation_path = path
                image.missing = True
                self.issue("missing_annotation", "issue", path, image)

        annotations = document["annotations"]
        annotation_counts = _id_counts(annotations)
        seen = set()
        for i, row in enumerate(annotations, 1):
            if not isinstance(row, dict):
                self.issue("invalid_annotation_record", "invalid_record", path, index=i)
                continue
            iid = row.get("image_id")
            image = images_by_id.get(iid) if _nonnegative_id(iid) else None
            aid = row.get("id")
            if not _nonnegative_id(aid):
                self.issue("invalid_annotation_id", "invalid_record", path, image, i)
                continue
            if annotation_counts[aid] > 1:
                self.issue("duplicate_annotation_id", "invalid_record", path, image, i)
                continue
            if not _nonnegative_id(iid) or iid not in images_by_id:
                self.issue("invalid_image_reference", "invalid_record", path, image, i)
                continue
            cid = row.get("category_id")
            if not _nonnegative_id(cid) or cid not in self.categories:
                self.issue("invalid_category_reference", "invalid_record", path, image, i)
                continue
            if "bbox" not in row and ("segmentation" in row or "keypoints" in row):
                self.issue("unsupported_annotation_type", "skipped_record", path, image, i)
                continue
            box = row.get("bbox")
            if (
                not isinstance(box, list)
                or len(box) != 4
                or any(type(v) not in (int, float) for v in box)
            ):
                self.issue("invalid_bbox_record", "invalid_record", path, image, i)
                continue
            try:
                x, y, w, h = map(float, box)
            except OverflowError:
                self.issue("nonfinite_bbox", "invalid_record", path, image, i)
                continue
            if not all(math.isfinite(v) for v in (x, y, w, h)):
                self.issue("nonfinite_bbox", "invalid_record", path, image, i)
                continue
            if w <= 0 or h <= 0:
                self.issue("nonpositive_bbox", "invalid_record", path, image, i)
                continue
            if x < 0 or y < 0:
                self.issue("bbox_out_of_bounds", "invalid_record", path, image, i)
                continue
            if image is None or not image.inspected:
                self.issue("image_geometry_unavailable", "skipped_record", path, image, i)
                continue
            width, height = image.dimensions.width, image.dimensions.height
            if (
                x >= width
                or y >= height
                or w > width
                or h > height
                or x / width + w / width > 1 + _EPS
                or y / height + h / height > 1 + _EPS
            ):
                self.issue("bbox_out_of_bounds", "invalid_record", path, image, i)
                continue
            key = (iid, cid, x, y, w, h)
            if key in seen:
                self.issue("repeated_annotation", "invalid_record", path, image, i)
                continue
            area = (w / width) * (h / height)
            if area <= 0:
                self.issue("unrepresentable_bbox_area", "invalid_record", path, image, i)
                continue
            seen.add(key)
            image.objects.append(
                ObjectRecord(class_id=cid, record_index=i, area_fraction=min(area, 1.0))
            )

    def finish(self) -> AnnotationReport:
        return AnnotationReport(
            config=self.config,
            categories=tuple(
                Category(class_id=k, name=v) for k, v in sorted(self.categories.items())
            ),
            categories_known=self.categories_known,
            images=tuple(self.images[key].finish() for key in sorted(self.images)),
            issues=tuple(self.issues),
            discovery_issue_count=len(self.scan.discovery_issues),
        )


def _valid_category_name(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _nonnegative_id(value: object) -> bool:
    return type(value) is int and value >= 0


def _positive_id(value: object) -> bool:
    return _nonnegative_id(value) and value > 0


def _id_counts(rows: list) -> Counter:
    return Counter(
        row["id"] for row in rows if isinstance(row, dict) and _nonnegative_id(row.get("id"))
    )


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def validate_annotations(
    root: Path, scan: ScanResult, config: AnnotationConfig, dimensions: dict[str, ImageDimensions]
) -> AnnotationReport:
    validator = _Validator(root, scan, config, dimensions)
    if config.format == "yolo":
        validator.yolo()
    else:
        validator.coco()
    return validator.finish()
