"""Typer entry point."""

import os
from collections import Counter
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from visionaudit.annotation_models import AnnotationConfig
from visionaudit.association import verify_association as check_association
from visionaudit.association import write_association
from visionaudit.audit import AuditConfig, run_audit
from visionaudit.duplicate_models import DuplicateConfig, DuplicateScanResult, SplitConfig
from visionaudit.extended_models import ExtendedScanResult
from visionaudit.quality_models import QualityConfig, QualityScanResult
from visionaudit.reports import export_reports, safe_output_dir
from visionaudit.scanner import DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_PIXELS
from visionaudit.statistics import StatisticsConfig

app = typer.Typer(
    help="Audit local computer vision datasets.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


def show_version(value: bool) -> None:
    if value:
        typer.echo(f"VisionAudit {version('visionaudit')}")
        raise typer.Exit()


@app.callback()
def main(
    version_flag: Annotated[
        bool, typer.Option("--version", callback=show_version, is_eager=True, help="Show version")
    ] = False,
) -> None:
    """VisionAudit command line."""


@app.command()
def associate(
    descriptor: Annotated[Path, typer.Option(help="Local OpenDatasets descriptor JSON")],
    report: Annotated[Path, typer.Option(help="Local full audit.json export")],
    output: Annotated[Path, typer.Option(help="New association JSON (outside the dataset)")],
) -> None:
    """Bind a user-selected catalog identity to existing local audit evidence."""
    try:
        write_association(descriptor, report, output)
    except (OSError, ValueError):
        typer.echo("Error: invalid inputs or unsafe/existing association output.", err=True)
        raise typer.Exit(2) from None
    typer.echo("Association saved locally. This is not a dataset identity or quality certificate.")


@app.command("verify-association")
def verify_association_command(
    descriptor: Annotated[Path, typer.Option(help="Retained OpenDatasets descriptor JSON")],
    report: Annotated[Path, typer.Option(help="Local full audit.json export")],
    association: Annotated[Path, typer.Option(help="Saved local association JSON")],
) -> None:
    """Verify report bytes and descriptor against their saved local association."""
    try:
        check_association(descriptor, report, association)
    except (OSError, ValueError):
        typer.echo("Error: invalid inputs or association mismatch.", err=True)
        raise typer.Exit(2) from None
    typer.echo("Association matches retained descriptor and report; not a quality certificate.")


@app.command()
def scan(
    dataset: Annotated[Path, typer.Argument(help="Local dataset directory")],
    as_json: Annotated[bool, typer.Option("--json", help="Emit all records as JSON")] = False,
    max_pixels: Annotated[
        int, typer.Option("--max-pixels", min=1, help="Maximum pixels decoded per image")
    ] = DEFAULT_MAX_PIXELS,
    max_file_bytes: Annotated[
        int, typer.Option("--max-file-bytes", min=1, help="Maximum encoded bytes per file")
    ] = DEFAULT_MAX_FILE_BYTES,
    quality: Annotated[bool, typer.Option("--quality", help="Measure image quality")] = False,
    blur_threshold: Annotated[
        float | None, typer.Option(help="Warn below Laplacian variance (default: 100)")
    ] = None,
    dark_threshold: Annotated[
        float | None, typer.Option(help="Warn below mean intensity (default: 40)")
    ] = None,
    bright_threshold: Annotated[
        float | None, typer.Option(help="Warn above mean intensity (default: 215)")
    ] = None,
    contrast_threshold: Annotated[
        float | None, typer.Option(help="Warn below intensity stddev (default: 20)")
    ] = None,
    min_width: Annotated[int | None, typer.Option(help="Minimum width (default: 64)")] = None,
    min_height: Annotated[int | None, typer.Option(help="Minimum height (default: 64)")] = None,
    min_aspect_ratio: Annotated[
        float | None, typer.Option(help="Optional minimum width/height ratio")
    ] = None,
    max_aspect_ratio: Annotated[
        float | None, typer.Option(help="Optional maximum width/height ratio")
    ] = None,
    duplicates: Annotated[
        bool, typer.Option("--duplicates", help="Find duplicate candidates")
    ] = False,
    leakage: Annotated[
        bool, typer.Option("--leakage", help="Report cross-split duplicate evidence")
    ] = False,
    hamming_threshold: Annotated[
        int | None, typer.Option(help="pHash distance threshold (default: 8)")
    ] = None,
    max_comparisons: Annotated[
        int | None, typer.Option(help="Maximum index distance comparisons")
    ] = None,
    max_matches: Annotated[
        int | None, typer.Option(help="Maximum near-match output records")
    ] = None,
    train_prefix: Annotated[
        list[str] | None,
        typer.Option("--train-prefix", help="Training directory prefix; repeatable"),
    ] = None,
    validation_prefix: Annotated[
        list[str] | None,
        typer.Option("--validation-prefix", help="Validation directory prefix; repeatable"),
    ] = None,
    test_prefix: Annotated[
        list[str] | None, typer.Option("--test-prefix", help="Testing directory prefix; repeatable")
    ] = None,
    auto_splits: Annotated[
        bool,
        typer.Option("--auto-splits/--no-auto-splits", help="Infer common split directory names"),
    ] = True,
    annotations: Annotated[
        str | None, typer.Option("--annotations", help="Object detection format: yolo or coco")
    ] = None,
    image_dir: Annotated[str | None, typer.Option(help="Dataset-relative image directory")] = None,
    label_dir: Annotated[
        str | None, typer.Option(help="YOLO label directory (default: labels)")
    ] = None,
    annotation_file: Annotated[
        str | None, typer.Option(help="COCO JSON path (default: annotations.json)")
    ] = None,
    class_file: Annotated[
        str | None, typer.Option(help="YOLO class names TXT (one per line)")
    ] = None,
    annotation_max_bytes: Annotated[
        int | None, typer.Option(help="Maximum bytes per annotation file")
    ] = None,
    annotation_orientation: Annotated[
        str | None, typer.Option(help="Coordinate canvas: decoded or display")
    ] = None,
    statistics: Annotated[
        bool, typer.Option("--statistics", help="Compute descriptive dataset statistics")
    ] = False,
    min_class_objects: Annotated[
        int | None, typer.Option(help="Underrepresented class object threshold")
    ] = None,
    report_dir: Annotated[
        Path | None, typer.Option(help="Output directory outside dataset")
    ] = None,
    report_format: Annotated[
        list[str] | None, typer.Option(help="Repeat: json, csv, html (default all)")
    ] = None,
    min_class_proportion: Annotated[
        float | None, typer.Option(help="Underrepresented class proportion threshold")
    ] = None,
) -> None:
    """Discover and inspect common image formats recursively."""
    overrides = {
        "blur_threshold": blur_threshold,
        "dark_threshold": dark_threshold,
        "bright_threshold": bright_threshold,
        "contrast_threshold": contrast_threshold,
        "min_width": min_width,
        "min_height": min_height,
        "min_aspect_ratio": min_aspect_ratio,
        "max_aspect_ratio": max_aspect_ratio,
    }
    values = {name: value for name, value in overrides.items() if value is not None}
    if values and not quality:
        typer.echo("Error: quality threshold options require --quality.", err=True)
        raise typer.Exit(2)
    try:
        config = QualityConfig.model_validate(values) if quality else None
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors())
        typer.echo(f"Error: invalid quality thresholds: {messages}", err=True)
        raise typer.Exit(2) from None
    duplicate_values = {
        name: value
        for name, value in {
            "hamming_threshold": hamming_threshold,
            "max_comparisons": max_comparisons,
            "max_matches": max_matches,
        }.items()
        if value is not None
    }
    if not duplicates and (leakage or duplicate_values):
        typer.echo("Error: leakage and duplicate configuration require --duplicates.", err=True)
        raise typer.Exit(2)
    if not (duplicates or statistics) and (
        train_prefix or validation_prefix or test_prefix or not auto_splits
    ):
        typer.echo("Error: split configuration requires --duplicates or --statistics.", err=True)
        raise typer.Exit(2)
    if annotations is None and any(
        v is not None
        for v in (
            label_dir,
            annotation_file,
            class_file,
            annotation_max_bytes,
            annotation_orientation,
        )
    ):
        typer.echo("Error: annotation configuration requires --annotations.", err=True)
        raise typer.Exit(2)
    if image_dir is not None and annotations is None and not statistics:
        typer.echo("Error: --image-dir requires --annotations or --statistics.", err=True)
        raise typer.Exit(2)
    if not statistics and (min_class_objects is not None or min_class_proportion is not None):
        typer.echo("Error: imbalance thresholds require --statistics.", err=True)
        raise typer.Exit(2)
    if (
        annotations == "yolo"
        and annotation_file is not None
        or annotations == "coco"
        and (label_dir is not None or class_file is not None)
    ):
        typer.echo("Error: use format-specific annotation paths.", err=True)
        raise typer.Exit(2)
    duplicate_config = None
    try:
        splits = SplitConfig(
            train=tuple(train_prefix or ()),
            validation=tuple(validation_prefix or ()),
            test=tuple(test_prefix or ()),
            auto_detect=auto_splits,
        )
        if duplicates:
            duplicate_config = DuplicateConfig.model_validate(
                {**duplicate_values, "splits": splits, "leakage": leakage}
            )
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors())
        typer.echo(f"Error: invalid duplicate/split configuration: {messages}", err=True)
        raise typer.Exit(2) from None
    try:
        annotation_config = (
            AnnotationConfig.model_validate(
                {
                    k: v
                    for k, v in {
                        "format": annotations,
                        "image_dir": image_dir,
                        "label_dir": label_dir,
                        "annotation_file": annotation_file,
                        "class_file": class_file,
                        "max_annotation_bytes": annotation_max_bytes,
                        "coordinate_space": annotation_orientation,
                    }.items()
                    if v is not None
                }
            )
            if annotations is not None
            else None
        )
        statistics_config = (
            StatisticsConfig.model_validate(
                {
                    k: v
                    for k, v in {
                        "image_dir": image_dir,
                        "splits": splits,
                        "min_class_objects": min_class_objects,
                        "min_class_proportion": min_class_proportion,
                    }.items()
                    if v is not None
                }
            )
            if statistics
            else None
        )
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors())
        typer.echo(f"Error: invalid annotation/statistics configuration: {messages}", err=True)
        raise typer.Exit(2) from None
    if report_format and report_dir is None:
        typer.echo("Error: --report-format requires --report-dir.", err=True)
        raise typer.Exit(2)
    formats = tuple(dict.fromkeys(report_format or ["json", "csv", "html"]))
    if not set(formats) <= {"json", "csv", "html"}:
        typer.echo("Error: report formats must be json, csv or html.", err=True)
        raise typer.Exit(2)
    try:
        audit_config = AuditConfig(
            max_pixels=max_pixels,
            max_file_bytes=max_file_bytes,
            quality=config,
            duplicates=duplicate_config,
            annotations=annotation_config,
            statistics=statistics_config,
        )
        if report_dir is not None:
            safe_output_dir(dataset, report_dir)
        report = run_audit(dataset, audit_config)
        result = report.result
    except OSError:
        typer.echo("Error: dataset root must be an accessible directory.", err=True)
        raise typer.Exit(2) from None
    except ValueError:
        typer.echo("Error: invalid audit configuration or unsafe report directory.", err=True)
        raise typer.Exit(2) from None
    if report_dir is not None:
        try:
            export_reports(report, dataset, report_dir, formats)
        except (OSError, ValueError):
            typer.echo(
                "Error: report export failed; check location, existing files and permissions.",
                err=True,
            )
            raise typer.Exit(1) from None

    if as_json:
        typer.echo(result.model_dump_json(indent=2))
        return

    summary = result.summary
    typer.echo(f"Scanned {summary.total_files} regular files")
    typer.echo(f"Image candidates: {summary.image_candidates}")
    typer.echo(f"Readable: {summary.readable} | Unreadable: {summary.unreadable}")
    typer.echo(f"Unsupported: {summary.unsupported} | Skipped: {summary.skipped}")
    typer.echo(f"Discovery issues: {summary.discovery_issues}")
    if summary.unreadable:
        typer.echo("Unreadable files (up to 10):")
        failures = (record for record in result.records if record.readable is False)
        for record in islice(failures, 10):
            typer.echo(f"  {record.relative_path!r}: {record.reason}")
    if summary.discovery_issues:
        typer.echo("Some paths were not inspected; use --json for details.")
    if isinstance(result, QualityScanResult):
        report = result.quality_summary
        typer.echo(f"Quality analyzed: {report.analyzed} | Failed: {report.failed}")
        typer.echo(f"Image candidates not analyzed: {report.not_analyzed}")
        typer.echo(f"Images with heuristic warnings: {report.images_with_warnings}")
        for code, count in sorted(report.issue_counts.items()):
            typer.echo(f"  {code}: {count}")
        typer.echo("Quality warnings are not automatic removal recommendations.")
        typer.echo("Use --json for measurements, thresholds and per-file details.")
    if isinstance(result, DuplicateScanResult):
        analysis = result.duplicates
        report = analysis.summary
        typer.echo(
            f"Exact duplicate groups: {report.exact_groups} | "
            f"Redundant files: {report.redundant_files}"
        )
        typer.echo(f"Heuristic near-duplicate pairs: {report.near_matches}")
        typer.echo(f"Hash failures: SHA-256 {report.sha256_failed} | pHash {report.phash_failed}")
        typer.echo(f"Excluded image candidates: {report.excluded_candidates}")
        typer.echo(
            f"Unassigned splits: {report.unassigned_images} "
            f"(ambiguous: {report.ambiguous_assignments})"
        )
        if not report.search_complete:
            typer.echo(f"Near-duplicate search INCOMPLETE: {analysis.search.limit_reason}")
        elif not report.analysis_complete:
            typer.echo(
                "Duplicate analysis INCOMPLETE: check excluded candidates, "
                "hash failures or discovery issues."
            )
        if analysis.config.leakage:
            typer.echo(f"Cross-split leakage findings: {report.leakage_findings}")
            counts = Counter((f.split_pair, f.duplicate_type) for f in analysis.leakage_findings)
            for (pair, kind), count in sorted(counts.items()):
                typer.echo(f"  {pair} ({kind}): {count}")
            if not report.leakage_complete:
                typer.echo(
                    "Leakage analysis INCOMPLETE: check coverage, search limits "
                    "and split assignments."
                )
        typer.echo("Near-duplicate matches are heuristic; review before taking action.")
        typer.echo("Use --json for hashes, group members, distances and split evidence.")
    elif not isinstance(result, (QualityScanResult, ExtendedScanResult)):
        typer.echo("Use --json to view per-file metadata.")
    if isinstance(result, ExtendedScanResult):
        if result.annotations is not None:
            annotation_summary = result.annotations.summary
            typer.echo(f"Annotation format: {result.annotations.config.format}")
            typer.echo(
                f"Annotated: {annotation_summary.annotated_images} | Background: "
                f"{annotation_summary.background_images} | "
                f"Missing: {annotation_summary.missing_annotations}"
            )
            typer.echo(
                f"Valid records: {annotation_summary.valid_records} | Invalid: "
                f"{annotation_summary.invalid_records} | "
                f"Skipped: {annotation_summary.skipped_records}"
            )
            if not annotation_summary.coverage_complete:
                typer.echo("Annotation coverage INCOMPLETE; inspect the issues in JSON.")
        if result.statistics is not None:
            stats = result.statistics
            if not stats.coverage_complete:
                typer.echo(f"Statistics coverage INCOMPLETE: {stats.scope_issue or 'check report'}")
            typer.echo(
                f"Statistics: {stats.total_images} images | {stats.readable_images} readable"
            )
            if stats.annotations is not None:
                objects = stats.annotations
                typer.echo(
                    f"Valid objects: {objects.valid_objects} | "
                    f"Classes: {len(objects.class_frequencies)}"
                )
                ratio = objects.imbalance_ratio
                typer.echo(f"Imbalance ratio: {ratio if ratio is not None else 'undefined'}")
            typer.echo("Use --json for detailed statistics and class distributions.")


@app.command()
def serve(
    dataset_root: Annotated[Path, typer.Option(help="Explicit local allowed dataset root")],
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8000,
    workers: Annotated[int, typer.Option(min=1, max=2, help="Concurrent audit jobs")] = 1,
    capacity: Annotated[int, typer.Option(min=1, max=8, help="Maximum retained jobs")] = 4,
) -> None:
    """Serve the authenticated local API on loopback only."""
    try:
        import uvicorn

        from visionaudit.api import create_app
    except ImportError:
        typer.echo('Error: install VisionAudit with the "[api]" extra.', err=True)
        raise typer.Exit(2) from None
    try:
        application = create_app(
            dataset_root,
            os.environ.get("VISIONAUDIT_TOKEN", ""),
            port=port,
            workers=workers,
            capacity=capacity,
        )
    except (OSError, ValueError):
        typer.echo(
            "Error: configure an accessible non-symlink root, private token and valid job limits.",
            err=True,
        )
        raise typer.Exit(2) from None
    uvicorn.run(application, host="127.0.0.1", port=port, access_log=False, proxy_headers=False)
