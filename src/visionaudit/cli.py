"""Typer entry point."""

from importlib.metadata import version
from itertools import islice
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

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
    try:
        result = scan_dataset(
            dataset, max_pixels=max_pixels, max_file_bytes=max_file_bytes, quality=config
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
    else:
        typer.echo("Use --json to view per-file metadata.")
