"""Typer entry point."""

from importlib.metadata import version
from itertools import islice
from pathlib import Path
from typing import Annotated

import typer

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
) -> None:
    """Discover and inspect common image formats recursively."""
    try:
        result = scan_dataset(dataset, max_pixels=max_pixels, max_file_bytes=max_file_bytes)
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
    typer.echo("Use --json to view per-file metadata.")
