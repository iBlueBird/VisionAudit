"""Typer entry point."""

from collections import Counter
from importlib.metadata import version
from itertools import islice
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from visionaudit.duplicate_models import DuplicateConfig, DuplicateScanResult, SplitConfig
from visionaudit.quality_models import QualityConfig, QualityScanResult
from visionaudit.scanner import DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_PIXELS, scan_dataset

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
    if not duplicates and (
        leakage
        or duplicate_values
        or train_prefix
        or validation_prefix
        or test_prefix
        or not auto_splits
    ):
        typer.echo("Error: leakage and duplicate configuration require --duplicates.", err=True)
        raise typer.Exit(2)
    duplicate_config = None
    if duplicates:
        try:
            splits = SplitConfig(
                train=tuple(train_prefix or ()),
                validation=tuple(validation_prefix or ()),
                test=tuple(test_prefix or ()),
                auto_detect=auto_splits,
            )
            duplicate_config = DuplicateConfig.model_validate(
                {
                    **duplicate_values,
                    "splits": splits,
                    "leakage": leakage,
                }
            )
        except ValidationError as exc:
            messages = "; ".join(error["msg"] for error in exc.errors())
            typer.echo(f"Error: invalid duplicate/split configuration: {messages}", err=True)
            raise typer.Exit(2) from None
    try:
        result = scan_dataset(
            dataset,
            max_pixels=max_pixels,
            max_file_bytes=max_file_bytes,
            quality=config,
            duplicates=duplicate_config,
        )
    except OSError:
        typer.echo("Error: dataset root must be an accessible directory.", err=True)
        raise typer.Exit(2) from None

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
    elif not isinstance(result, QualityScanResult):
        typer.echo("Use --json to view per-file metadata.")
