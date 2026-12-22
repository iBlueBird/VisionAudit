"""Exercise the real Typer application and its serialized report."""

import json
from importlib.metadata import version

from PIL import Image
from typer.testing import CliRunner

from visionaudit.cli import app

runner = CliRunner()


def test_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "scan" in result.output


def test_version():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"VisionAudit {version('visionaudit')}"


def test_json_report(tmp_path):
    with Image.new("RGB", (3, 4)) as img:
        img.save(tmp_path / "sample.png")
    result = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["summary"]["readable"] == 1
    assert report["records"][0]["width"] == 3
    assert report["records"][0]["readable"] is True


def test_summary_and_invalid_root(tmp_path):
    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "Scanned 0 regular files" in result.output
    result = runner.invoke(app, ["scan", str(tmp_path / "missing")])
    assert result.exit_code == 2
    assert "accessible directory" in result.output


def test_max_pixels_rejected(tmp_path):
    result = runner.invoke(app, ["scan", str(tmp_path), "--max-pixels", "0"])
    assert result.exit_code == 2


def test_bad_file_does_not_abort_scan(tmp_path):
    (tmp_path / "bad.png").write_bytes(b"bad")
    result = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["summary"]["unreadable"] == 1


def test_summary_lists_unreadable_paths(tmp_path):
    (tmp_path / "bad.png").write_bytes(b"invalid")
    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "Image candidates: 1" in result.output
    assert "bad.png" in result.output
    assert "decode_failed" in result.output


def test_max_file_bytes_option(tmp_path):
    (tmp_path / "candidate.png").write_bytes(b"too large")
    result = runner.invoke(app, ["scan", str(tmp_path), "--max-file-bytes", "1", "--json"])
    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["records"][0]["reason"] == "file_size_limit"
    assert report["summary"]["skipped"] == 1
    invalid = runner.invoke(app, ["scan", str(tmp_path), "--max-file-bytes", "0"])
    assert invalid.exit_code == 2
