"""Step 5 report evidence, export safety and CLI compatibility."""

import csv
import json
from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError
from typer.testing import CliRunner

from visionaudit import (
    AnnotationConfig,
    AuditConfig,
    AuditReport,
    DuplicateConfig,
    QualityConfig,
    StatisticsConfig,
    run_audit,
)
from visionaudit.cli import app
from visionaudit.reports import export_reports, render_html, safe_cell


def sample(root: Path) -> Path:
    root.mkdir()
    for split in ("train", "test"):
        (root / "images" / split).mkdir(parents=True)
        (root / "labels" / split).mkdir(parents=True)
        Image.new("RGB", (80, 80), "gray").save(root / "images" / split / "a.png")
        (root / "labels" / split / "a.txt").write_text("0 .5 .5 .2 .2\n")
    (root / "classes.txt").write_text("=<script>alert(1)</script>\n")
    (root / "images" / "<bad>.png").write_bytes(b"not an image")
    Image.new("RGB", (80, 80), "white").save(root / "=@danger.png")
    return root


def full_config() -> AuditConfig:
    return AuditConfig(
        quality=QualityConfig(),
        duplicates=DuplicateConfig(leakage=True),
        annotations=AnnotationConfig(format="yolo", class_file="classes.txt"),
        statistics=StatisticsConfig(),
    )


@pytest.mark.parametrize("value", [0, -1, True, 1.5, "1"])
def test_config_invalid_limits(value):
    with pytest.raises(ValidationError):
        AuditConfig(max_pixels=value)


def test_config_scope_conflict():
    with pytest.raises(ValidationError):
        AuditConfig(
            annotations=AnnotationConfig(format="yolo"),
            statistics=StatisticsConfig(image_dir="different"),
        )


def test_report_roundtrip_full(tmp_path):
    root = sample(tmp_path / "dataset")
    report = run_audit(root, full_config())
    raw = report.model_dump_json()
    restored = AuditReport.model_validate_json(raw)
    assert restored.model_dump_json() == raw
    assert str(root) not in raw
    assert report.result.duplicates.summary.exact_groups == 1
    assert report.result.duplicates.summary.leakage_findings == 1
    assert report.result.annotations.summary.valid_records == 2
    assert report.result.statistics.annotations.class_frequencies[0].object_count == 2
    assert report.coverage["duplicates"] == "incomplete"
    assert report.coverage["quality"] == "incomplete"
    assert report.coverage["annotations"] == "incomplete"


@pytest.mark.parametrize("field", ["coverage", "summary", "schema", "config"])
def test_report_tampering(tmp_path, field):
    data = run_audit(tmp_path, AuditConfig()).model_dump(mode="json")
    if field == "coverage":
        data["coverage"]["integrity"] = "disabled"
    elif field == "summary":
        data["result"]["summary"]["readable"] = 9
    elif field == "config":
        data["config"]["quality"] = {}
    else:
        data["schema_version"] = "2.0"
    with pytest.raises(ValidationError):
        AuditReport.model_validate(data)


def test_empty_and_disabled(tmp_path):
    report = run_audit(tmp_path, AuditConfig(quality=QualityConfig()))
    assert report.coverage["quality"] == "complete"
    assert report.coverage["annotations"] == "disabled"
    assert report.result.quality_summary.analyzed == 0


def test_all_exports_and_no_overwrite(tmp_path):
    root = sample(tmp_path / "dataset")
    target = tmp_path / "reports"
    report = run_audit(root, full_config())
    paths = export_reports(report, root, target, ("json", "csv", "html"))
    assert len(paths) == 9
    assert AuditReport.model_validate_json((target / "audit.json").read_text()) == report
    with (target / "classes.csv").open(newline="") as f:
        row = next(csv.DictReader(f))
        assert row["name"] == "'=<script>alert(1)</script>"
        assert row["object_count"] == "2"
    with (target / "images.csv").open(newline="") as f:
        assert any(row["path"] == "'=@danger.png" for row in csv.DictReader(f))
    html = (target / "audit.html").read_text()
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert str(root) not in html
    assert "<meter" in html
    assert "http://" not in html and "https://" not in html
    before = (target / "audit.json").read_bytes()
    with pytest.raises(FileExistsError):
        export_reports(report, root, target, ("json", "csv", "html"))
    assert (target / "audit.json").read_bytes() == before


@pytest.mark.parametrize("value", ["=x", "+x", "-x", "@x", "  =x", "\ttext", "＝x", "\ntext"])
def test_formula_injection(value):
    assert safe_cell(value) == "'" + value
    assert safe_cell("\ufeff=x") == "'\ufeff=x"
    assert safe_cell(-3) == -3
    assert safe_cell(None) is None


def test_csv_quoting_and_html_limit(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    name = 'comma,"quote".png'
    Image.new("RGB", (1, 1)).save(root / name)
    for i in range(101):
        (root / f"extra{i:03}.txt").touch()
    report = run_audit(root, AuditConfig())
    assert "More rows exist" in render_html(report)
    output = tmp_path / "output"
    export_reports(report, root, output, ("csv",))
    with (output / "images.csv").open(newline="") as f:
        assert name in [row["path"] for row in csv.DictReader(f)]
    with (output / "coverage.csv").open(newline="") as f:
        assert {"module": "quality", "status": "disabled"} in list(csv.DictReader(f))


def test_unsafe_output(tmp_path):
    root = sample(tmp_path / "dataset")
    report = run_audit(root, AuditConfig())
    with pytest.raises(ValueError):
        export_reports(report, root, root / "reports", ("json",))
    assert not (root / "reports").exists()
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError):
        export_reports(report, root, link / "reports", ("json",))
    outside = tmp_path / "outside"
    outside.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        export_reports(report, root, alias, ("json",))
    with pytest.raises(ValueError):
        export_reports(report, root, alias / ".." / "more", ("json",))
    (outside / "audit.json").symlink_to(tmp_path / "missing")
    with pytest.raises(FileExistsError):
        export_reports(report, root, outside, ("json",))
    assert not (tmp_path / "missing").exists()
    loop = tmp_path / "loop"
    loop.symlink_to(loop, target_is_directory=True)
    with pytest.raises(ValueError):
        export_reports(report, root, loop / "report", ("json",))


def test_cli_report_preserves_legacy_json(tmp_path):
    root = sample(tmp_path / "dataset")
    cli = CliRunner()
    args = ["scan", str(root), "--quality", "--duplicates", "--json"]
    old = cli.invoke(app, args)
    assert old.exit_code == 0, old.output
    output = tmp_path / "out"
    new = cli.invoke(app, [*args, "--report-dir", str(output), "--report-format", "json"])
    assert new.exit_code == 0, new.output
    assert old.stdout == new.stdout
    assert json.loads(old.stdout) == json.loads((output / "audit.json").read_text())["result"]
    assert cli.invoke(app, [*args, "--report-dir", str(output)]).exit_code == 1
    assert cli.invoke(app, [*args, "--report-format", "csv"]).exit_code == 2
    assert cli.invoke(app, [*args, "--report-dir", str(root / "out")]).exit_code == 2


def test_report_rejects_tampered_image_limits_and_duplicate_paths(tmp_path):
    Image.new("RGB", (8, 8)).save(tmp_path / "image.png")
    data = run_audit(tmp_path, AuditConfig()).model_dump(mode="json")
    data["config"]["max_pixels"] = 63
    with pytest.raises(ValidationError):
        AuditReport.model_validate(data)
    data["config"]["max_pixels"] = 64
    data["config"]["max_file_bytes"] = 1
    with pytest.raises(ValidationError):
        AuditReport.model_validate(data)
    data = run_audit(tmp_path, AuditConfig()).model_dump(mode="json")
    data["result"]["records"].append(data["result"]["records"][0])
    for field in ("total_files", "image_candidates", "readable"):
        data["result"]["summary"][field] += 1
    with pytest.raises(ValidationError, match="duplicate inventory"):
        AuditReport.model_validate(data)


def test_default_statistics_config_is_validated(tmp_path):
    data = run_audit(tmp_path, AuditConfig(statistics=StatisticsConfig())).model_dump(mode="json")
    data["result"]["statistics"]["config"]["splits"]["auto_detect"] = False
    with pytest.raises(ValidationError, match="statistics configuration mismatch"):
        AuditReport.model_validate(data)


def test_failed_filesystem_read_is_incomplete(tmp_path, monkeypatch):
    from visionaudit import scanner

    Image.new("RGB", (8, 8)).save(tmp_path / "image.png")

    def fail(*args, **kwargs):
        raise PermissionError("fixture permission denied")

    monkeypatch.setattr(scanner, "_open_no_follow", fail)
    report = run_audit(tmp_path, AuditConfig())
    assert report.result.summary.unreadable == 1
    assert report.coverage["integrity"] == "incomplete"


@pytest.mark.parametrize(
    "text",
    [
        " \ufeff \ufeff =1+1",
        " \u200b+1",
        " \x01-1",
        " \tplain",
        "\u2060@x",
    ],
)
def test_formula_hidden_leading_characters(text):
    assert safe_cell(text) == "'" + text


def test_long_html_cells_are_limited_but_json_and_csv_keep_evidence(tmp_path):
    root = sample(tmp_path / "dataset")
    label = "<unsafe>" + "x" * 5000
    (root / "classes.txt").write_text(label + "\n")
    report = run_audit(root, full_config())
    output = tmp_path / "out"
    export_reports(report, root, output, ("json", "csv", "html"))
    html = (output / "audit.html").read_text()
    assert "truncated; see JSON" in html and "<unsafe>" not in html
    assert "x" * 5000 not in html
    assert label in (output / "audit.json").read_text()
    with (output / "classes.csv").open(newline="") as f:
        assert next(csv.DictReader(f))["name"] == label


def test_existing_destination_created_during_staging_is_not_overwritten(tmp_path, monkeypatch):
    from visionaudit import reports

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    output = tmp_path / "out"
    report = run_audit(dataset, AuditConfig())
    real_write = reports._write_report

    def write_and_create(stream, name, result):
        real_write(stream, name, result)
        (output / name).write_text("other writer")

    monkeypatch.setattr(reports, "_write_report", write_and_create)
    with pytest.raises(FileExistsError):
        export_reports(report, dataset, output, ("json",))
    assert (output / "audit.json").read_text() == "other writer"
    assert not list(output.glob(".visionaudit-*"))


def test_output_directory_replaced_after_staging(tmp_path, monkeypatch):
    import os

    from visionaudit import reports

    if not (hasattr(os, "O_NOFOLLOW") and os.link in os.supports_dir_fd):
        pytest.skip("requires directory descriptor support")
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    output = tmp_path / "out"
    moved = tmp_path / "moved"
    report = run_audit(dataset, AuditConfig())
    real_write = reports._write_report

    def write_and_move(stream, name, result):
        real_write(stream, name, result)
        output.rename(moved)
        output.symlink_to(dataset, target_is_directory=True)

    monkeypatch.setattr(reports, "_write_report", write_and_move)
    with pytest.raises(ValueError):
        export_reports(report, dataset, output, ("json",))
    assert not list(dataset.iterdir())
    assert not list(moved.iterdir())
