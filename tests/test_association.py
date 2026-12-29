"""Local discovery-to-audit integration; all image evidence is synthetic."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from PIL import Image
from typer.testing import CliRunner

from visionaudit import association as integration
from visionaudit.cli import app

runner = CliRunner()


def descriptor_value():
    return {
        "schema_version": "1.0",
        "dataset_id": "synthetic-test",
        "dataset_slug": "synthetic-test",
        "catalog_version": "a" * 64,
        "catalog_url": "https://ibluebird.github.io/OpenDatasets/dataset/synthetic-test/",
    }


def create_fixture(tmp_path, format="yolo"):
    dataset = tmp_path / "private-root"
    images = dataset / "private-images"
    labels = dataset / "private-labels"
    manifest = {"images": [], "annotations": [], "categories": [{"id": 7, "name": "box"}]}
    for image_id, split in enumerate(("train", "test"), 1):
        (images / split).mkdir(parents=True)
        image = images / split / "private-patient.png"
        Image.new("RGB", (80, 80), color="black").save(image)
        if format == "yolo":
            (labels / split).mkdir(parents=True)
            (labels / split / "private-patient.txt").write_text("0 0.5 0.5 0.5 0.5\n")
        else:
            manifest["images"].append(
                {
                    "id": image_id,
                    "file_name": f"{split}/private-patient.png",
                    "width": 80,
                    "height": 80,
                }
            )
            manifest["annotations"].append(
                {
                    "id": image_id,
                    "image_id": image_id,
                    "category_id": 7,
                    "bbox": [20, 20, 40, 40],
                }
            )
    if format == "yolo":
        annotation_options = ["--label-dir", "private-labels"]
    else:
        (dataset / "private-annotations.json").write_text(json.dumps(manifest))
        annotation_options = ["--annotation-file", "private-annotations.json"]
    output = tmp_path / "private-reports"
    result = runner.invoke(
        app,
        [
            "scan",
            str(dataset),
            "--quality",
            "--duplicates",
            "--leakage",
            "--annotations",
            format,
            "--image-dir",
            "private-images",
            *annotation_options,
            "--statistics",
            "--report-dir",
            str(output),
            "--report-format",
            "json",
        ],
    )
    assert result.exit_code == 0, result.output
    descriptor = tmp_path / "opendatasets.json"
    descriptor.write_text(json.dumps(descriptor_value()))
    return descriptor, output / "audit.json", output / "association.json"


def invoke_associate(descriptor, report, output):
    return runner.invoke(
        app,
        [
            "associate",
            "--descriptor",
            str(descriptor),
            "--report",
            str(report),
            "--output",
            str(output),
        ],
    )


def invoke_verify(descriptor, report, association):
    return runner.invoke(
        app,
        [
            "verify-association",
            "--descriptor",
            str(descriptor),
            "--report",
            str(report),
            "--association",
            str(association),
        ],
    )


@pytest.mark.parametrize("format", ["yolo", "coco"])
def test_end_to_end_association_private_and_integrity(tmp_path, monkeypatch, format):
    desc, report, output = create_fixture(tmp_path, format)
    raw = report.read_bytes()
    evidence = json.loads(raw)
    assert evidence["result"]["summary"]["readable"] == 2
    assert evidence["result"]["quality_summary"]["analyzed"] == 2
    assert evidence["result"]["duplicates"]["summary"]["exact_groups"] == 1
    assert evidence["result"]["duplicates"]["summary"]["leakage_findings"] == 1
    assert evidence["result"]["annotations"]["summary"]["valid_records"] == 2
    assert evidence["result"]["statistics"]["annotations"]["valid_objects"] == 2
    assert set(evidence["coverage"].values()) == {"complete"}

    def network_disabled(*args, **kwargs):
        raise AssertionError("association attempted networking")

    monkeypatch.setattr("socket.socket", network_disabled)
    result = invoke_associate(desc, report, output)
    assert result.exit_code == 0, result.output
    sidecar = output.read_text()
    data = json.loads(sidecar)
    assert data["catalog"] == descriptor_value()
    assert data["association_basis"] == "user_supplied_catalog_descriptor"
    assert data["report"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert data["report"]["visionaudit_version"] == evidence["visionaudit_version"]
    assert data["report"]["coverage"] == evidence["coverage"]
    assert data["report"]["bytes"] == len(raw)
    canonical_config = json.dumps(evidence["config"], sort_keys=True, separators=(",", ":"))
    assert (
        data["report"]["configuration_sha256"]
        == hashlib.sha256(canonical_config.encode("ascii")).hexdigest()
    )
    assert all(word not in sidecar for word in ["private", str(tmp_path), "relative_path"])
    assert invoke_verify(desc, report, output).exit_code == 0
    assert report.read_bytes() == raw
    if os.name == "posix":
        assert output.stat().st_mode & 0o077 == 0
    assert invoke_associate(desc, report, output).exit_code == 2
    assert output.read_text() == sidecar
    report.write_bytes(raw + b"\n")  # Structurally valid but bytewise altered.
    assert invoke_verify(desc, report, output).exit_code == 2
    report.write_bytes(raw)
    desc.write_text(json.dumps({**descriptor_value(), "catalog_version": "b" * 64}))
    assert invoke_verify(desc, report, output).exit_code == 2
    desc.write_text(json.dumps(descriptor_value()))
    data["report"]["sha256"] = "0" * 64
    output.write_text(json.dumps(data))
    assert invoke_verify(desc, report, output).exit_code == 2


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema_version", "2.0"),
        ("dataset_id", "../private"),
        ("dataset_id", "a"),
        ("dataset_slug", "cifar/10"),
        ("dataset_slug", "a" * 257),
        ("dataset_slug", "cifar--10"),
        ("catalog_version", "A" * 64),
        ("catalog_version", "1" * 63),
        ("catalog_url", "https://example.com/dataset/synthetic-test/"),
        ("catalog_url", "https://ibluebird.github.io/OpenDatasets/dataset/cifar-10/?x=1"),
        ("catalog_url", "https://ibluebird.github.io/OpenDatasets/datasets/cifar-10/"),
        ("dataset_id", None),
        ("private_path", "secret"),
    ],
)
def test_descriptor_invalid(tmp_path, key, value):
    path = tmp_path / "descriptor.json"
    path.write_text(json.dumps({**descriptor_value(), key: value}))
    with pytest.raises(ValueError):
        integration.read_descriptor(path)


def test_descriptor_valid_underscore_and_strict_json(tmp_path):
    path = tmp_path / "descriptor.json"
    path.write_text(json.dumps({**descriptor_value(), "dataset_id": "foo_1"}))
    assert integration.read_descriptor(path)["dataset_id"] == "foo_1"
    for raw in [b"[]", b"{}", b'{"x":1,"x":2}', b'{"x":NaN}', b"\xff", b""]:
        path.write_bytes(raw)
        with pytest.raises(ValueError):
            integration.read_descriptor(path)


def test_reject_legacy_json_invalid_report_and_bounds(tmp_path, monkeypatch):
    desc, report, output = create_fixture(tmp_path)
    old = report.read_bytes()
    data = json.loads(old)
    report.write_text(json.dumps(data["result"]))
    assert invoke_associate(desc, report, output).exit_code == 2
    data["coverage"]["integrity"] = "disabled"
    report.write_text(json.dumps(data))
    assert invoke_associate(desc, report, output).exit_code == 2
    report.write_bytes(old)
    monkeypatch.setattr(integration, "MAX_REPORT_BYTES", 10)
    assert invoke_associate(desc, report, output).exit_code == 2
    assert not output.exists()


def test_unsafe_inputs_and_destination(tmp_path):
    desc, report, output = create_fixture(tmp_path)
    link = tmp_path / "alias"
    try:
        link.symlink_to(report)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert invoke_associate(desc, link, output).exit_code == 2
    assert invoke_associate(desc, report, desc).exit_code == 2
    assert invoke_associate(desc, report, report).exit_code == 2
    output.symlink_to(tmp_path / "missing")
    assert invoke_associate(desc, report, output).exit_code == 2
    assert not (tmp_path / "missing").exists()
    parent_link = tmp_path / "folder"
    parent_link.symlink_to(output.parent, target_is_directory=True)
    assert invoke_associate(desc, report, parent_link / "other.json").exit_code == 2
    assert not (output.parent / "other.json").exists()


def test_no_network_imports_in_integration_module():
    # Integration uses only local paths and hashing; no external URL is opened.
    import ast

    tree = ast.parse(Path(integration.__file__).read_text())
    disallowed = {"socket", "requests", "httpx", "urllib", "subprocess"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] not in disallowed for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in disallowed
