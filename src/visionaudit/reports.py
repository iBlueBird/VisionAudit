"""Offline report exports. All file writes are exclusive and outside the dataset."""

import csv
import html
import json
import os
import tempfile
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from typing import Literal

from visionaudit.audit import AuditReport
from visionaudit.duplicate_models import DuplicateScanResult
from visionaudit.extended_models import ExtendedScanResult
from visionaudit.quality_models import QualityScanResult

ReportFormat = Literal["json", "csv", "html"]
DISPLAY_LIMIT = 100

TABLES = {
    "coverage": ("module", "status"),
    "images": (
        "path",
        "status",
        "reason",
        "format",
        "bytes",
        "width",
        "height",
        "quality_status",
        "blur_variance",
        "brightness_mean",
        "contrast_stddev",
        "display_width",
        "display_height",
        "quality_warnings",
    ),
    "discovery_issues": ("path", "reason"),
    "duplicates": ("type", "group", "path", "other_path", "distance", "split", "other_split"),
    "leakage": ("finding", "type", "side", "path", "split", "distance"),
    "annotation_issues": ("annotation_path", "image_path", "record_index", "kind", "code"),
    "classes": (
        "class_id",
        "name",
        "object_count",
        "image_count",
        "proportion",
        "underrepresented",
    ),
}


def rows(report: AuditReport, table: str) -> Iterator[tuple]:
    r = report.result
    if table == "coverage":
        yield from sorted(report.coverage.items())
    elif table == "images":
        quality = (
            {q.relative_path: q for q in r.quality_records}
            if isinstance(r, QualityScanResult)
            else {}
        )
        for record in r.records:
            q = quality.get(record.relative_path)
            m = q.measurements if q else None
            yield (
                record.relative_path,
                record.status,
                record.reason,
                record.format,
                record.size_bytes,
                record.width,
                record.height,
                q.status if q else None,
                m.blur_variance if m else None,
                m.brightness_mean if m else None,
                m.contrast_stddev if m else None,
                m.width if m else None,
                m.height if m else None,
                ";".join(i.code for i in q.issues) if q else None,
            )
    elif table == "discovery_issues":
        for d in r.discovery_issues:
            yield d.relative_path, d.reason
    elif table == "duplicates" and isinstance(r, DuplicateScanResult):
        for i, group in enumerate(r.duplicates.exact_groups, 1):
            for m in group.members:
                yield "exact", i, m.relative_path, None, None, m.split, None
        for m in r.duplicates.near_matches:
            yield (
                "near",
                None,
                m.left.relative_path,
                m.right.relative_path,
                m.hamming_distance,
                m.left.split,
                m.right.split,
            )
    elif table == "leakage" and isinstance(r, DuplicateScanResult):
        for i, f in enumerate(r.duplicates.leakage_findings, 1):
            for side, paths, split in (
                ("left", f.left_paths, f.left_split),
                ("right", f.right_paths, f.right_split),
            ):
                for path in paths:
                    yield i, f.duplicate_type, side, path, split, f.hamming_distance
    elif table == "annotation_issues" and isinstance(r, ExtendedScanResult) and r.annotations:
        for issue in r.annotations.issues:
            yield (
                issue.annotation_path,
                issue.image_path,
                issue.record_index,
                issue.kind,
                issue.code,
            )
    elif table == "classes" and isinstance(r, ExtendedScanResult) and r.statistics:
        if r.statistics.annotations:
            for c in r.statistics.annotations.class_frequencies:
                yield (
                    c.class_id,
                    c.name,
                    c.object_count,
                    c.image_count,
                    c.proportion,
                    c.underrepresented,
                )


def summary(report: AuditReport) -> dict:
    r = report.result
    data = {
        "schema_version": report.schema_version,
        "visionaudit_version": report.visionaudit_version,
        "coverage": report.coverage,
        "integrity": r.summary.model_dump(mode="json"),
        "limitations": report.limitations,
    }
    if isinstance(r, QualityScanResult):
        data["quality"] = r.quality_summary.model_dump(mode="json")
    if isinstance(r, DuplicateScanResult):
        data["duplicates"] = r.duplicates.summary.model_dump(mode="json")
        data["duplicate_search"] = r.duplicates.search.model_dump(mode="json")
    if isinstance(r, ExtendedScanResult):
        if r.annotations:
            data["annotations"] = r.annotations.summary.model_dump(mode="json")
        if r.statistics:
            s = r.statistics
            data["statistics"] = {
                "total_images": s.total_images,
                "readable_images": s.readable_images,
                "coverage_complete": s.coverage_complete,
                "scope_issue": s.scope_issue,
                "splits": [
                    {
                        "split": split.split,
                        "images": split.images,
                        "readable_images": split.readable_images,
                        "valid_objects": split.valid_objects,
                        "class_coverage_complete": split.class_coverage_complete,
                    }
                    for split in s.splits
                ],
                "valid_objects": s.annotations.valid_objects if s.annotations else None,
                "bbox_area_distribution": s.annotations.bbox_area_distribution
                if s.annotations
                else None,
                "imbalance_ratio": s.annotations.imbalance_ratio if s.annotations else None,
            }
    return data


def safe_cell(value):
    if not isinstance(value, str):
        return value
    # Ignore any sequence of leading whitespace, controls or format marks
    # when detecting formulas, not merely one BOM separated by whitespace.
    for char in value:
        if unicodedata.category(char) in ("Cc", "Cf"):
            return "'" + value
        if not char.isspace():
            if char in "=+-@＝＋－＠":
                return "'" + value
            break
    return value


def render_html(report: AuditReport) -> str:
    def e(value):
        text = "" if value is None else str(value)
        if len(text) > 1024:
            text = text[:1024] + "… [truncated; see JSON]"
        return html.escape(text, quote=True)

    parts = [
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        "<title>VisionAudit report</title><style>"
        "body{font:16px system-ui;background:#eef2f7;color:#15243a;margin:0}main{max-width:1200px;"
        "margin:auto;padding:24px}section{background:white;padding:20px;"
        "margin:16px 0;border-radius:12px;"
        "overflow:auto}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;"
        "border-bottom:1px solid #dbe3ed;overflow-wrap:anywhere}pre{white-space:pre-wrap}"
        "meter{width:180px;max-width:100%}</style><main><h1>VisionAudit | Dataset audit</h1>"
        "<p>Offline report. No source images embedded.</p>"
    ]
    parts.append(
        "<section><h2>Overview and coverage</h2><pre>"
        + html.escape(json.dumps(summary(report), ensure_ascii=False, indent=2), quote=True)
        + "</pre></section>"
    )
    parts.append(
        "<p>Each table displays up to 100 rows; long cells are truncated. "
        "See JSON for complete evidence.</p>"
    )
    for table, columns in TABLES.items():
        sample = list(islice(rows(report, table), DISPLAY_LIMIT + 1))
        parts.append(f"<section><h2>{e(table.replace('_', ' ').title())}</h2>")
        if table == "classes" and sample:
            maximum = max(row[2] for row in sample) or 1
            for row in sample[:DISPLAY_LIMIT]:
                parts.append(
                    f"<p>{e(row[1] if row[1] is not None else row[0])} "
                    f'<meter min="0" max="{maximum}" value="{row[2]}"></meter> {row[2]}</p>'
                )
        parts.append(
            "<table><thead><tr>"
            + "".join(f"<th>{e(c)}</th>" for c in columns)
            + "</tr></thead><tbody>"
        )
        for row in sample[:DISPLAY_LIMIT]:
            parts.append("<tr>" + "".join(f"<td>{e(v)}</td>" for v in row) + "</tr>")
        parts.append("</tbody></table>")
        parts.append(
            "<p>More rows exist; see complete exports.</p>"
            if len(sample) > DISPLAY_LIMIT
            else f"<p>{len(sample)} observed rows.</p>"
        )
        parts.append("</section>")
    return "".join(parts) + "</main></html>"


def safe_output_dir(dataset: Path, output: Path) -> Path:
    try:
        source = dataset.expanduser().resolve(strict=True)
    except RuntimeError as exc:
        raise ValueError("dataset root cannot be resolved") from exc
    raw = output.expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    target = Path(os.path.abspath(raw))
    for path in (raw, *raw.parents, target, *target.parents):
        if path.is_symlink():
            raise ValueError("report directory must not traverse symlinks")
    try:
        resolved = target.resolve()
    except RuntimeError as exc:
        raise ValueError("report directory cannot be resolved") from exc
    if target.is_relative_to(source) or resolved.is_relative_to(source):
        raise ValueError("report directory must be outside the input dataset")
    return target


def _write_report(stream, name: str, report: AuditReport) -> None:
    path = Path(name)
    if path.suffix == ".json":
        stream.write(report.model_dump_json(indent=2))
    elif path.suffix == ".html":
        stream.write(render_html(report))
    else:
        writer = csv.writer(stream)
        writer.writerow(TABLES[path.stem])
        writer.writerows(tuple(safe_cell(v) for v in row) for row in rows(report, path.stem))
    stream.flush()
    os.fsync(stream.fileno())


@contextmanager
def _directory_fd(target: Path):
    """Traverse real directories from the filesystem root, rejecting replaced symlinks."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(target.anchor, flags)
    try:
        for part in target.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _confirm_output(dataset: Path, target: Path, fd: int) -> None:
    if safe_output_dir(dataset, target) != target or not os.path.samestat(
        target.stat(follow_symlinks=False), os.fstat(fd)
    ):
        raise ValueError("report directory changed during export")


def _publish_anchored(report: AuditReport, dataset: Path, target: Path, names: list[str]) -> None:
    with _directory_fd(target) as output_fd:
        _confirm_output(dataset, target, output_fd)
        for name in names:
            try:
                os.stat(name, dir_fd=output_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise FileExistsError("one or more report files already exist")
        stage = ".visionaudit-" + uuid.uuid4().hex
        os.mkdir(stage, mode=0o700, dir_fd=output_fd)
        try:
            stage_fd = os.open(
                stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=output_fd
            )
            created = []
            try:
                for name in names:
                    fd = os.open(
                        name,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=stage_fd,
                    )
                    created.append(name)
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                        _write_report(stream, name, report)
                for name in names:
                    _confirm_output(dataset, target, output_fd)
                    os.link(
                        name, name, src_dir_fd=stage_fd, dst_dir_fd=output_fd, follow_symlinks=False
                    )
            finally:
                try:
                    for name in created:
                        os.unlink(name, dir_fd=stage_fd)
                finally:
                    os.close(stage_fd)
        finally:
            os.rmdir(stage, dir_fd=output_fd)


def _publish_portable(report: AuditReport, dataset: Path, target: Path, names: list[str]) -> None:
    # For platforms without directory descriptors, retain exclusive publication and
    # recheck paths; concurrent filesystem changes are outside the supported model.
    target.mkdir(parents=True, exist_ok=True)
    if any(os.path.lexists(target / name) for name in names):
        raise FileExistsError("one or more report files already exist")
    original = target.stat()
    with tempfile.TemporaryDirectory(prefix=".visionaudit-", dir=target) as staging:
        for name in names:
            temp = Path(staging) / name
            with temp.open("x", encoding="utf-8", newline="") as stream:
                _write_report(stream, name, report)
            os.chmod(temp, 0o600)
        for name in names:
            if safe_output_dir(dataset, target) != target or not os.path.samestat(
                original, target.stat()
            ):
                raise ValueError("report directory changed during export")
            os.link(Path(staging) / name, target / name)


def export_reports(
    report: AuditReport, dataset: Path, output: Path, formats: tuple[ReportFormat, ...]
) -> tuple[Path, ...]:
    if not formats or not set(formats) <= {"json", "csv", "html"}:
        raise ValueError("select json, csv and/or html report formats")
    target = safe_output_dir(dataset, output)
    names = []
    if "json" in formats:
        names.append("audit.json")
    if "html" in formats:
        names.append("audit.html")
    if "csv" in formats:
        names.extend(f"{table}.csv" for table in TABLES)
    if (
        hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
        and {os.open, os.mkdir, os.stat, os.link, os.unlink, os.rmdir} <= os.supports_dir_fd
    ):
        _publish_anchored(report, dataset, target, names)
    else:
        _publish_portable(report, dataset, target, names)
    return tuple(target / name for name in names)
