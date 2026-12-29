"""Reproduce a local YOLO audit; use only images generated in this example."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image


def main() -> None:
    cli = shutil.which("visionaudit")
    if cli is None:
        raise SystemExit("Install VisionAudit in the active environment first.")

    with TemporaryDirectory(prefix="visionaudit-example-") as temporary:
        root = Path(temporary)
        dataset = root / "dataset"
        for split in ("train", "test"):
            images = dataset / "images" / split
            labels = dataset / "labels" / split
            images.mkdir(parents=True)
            labels.mkdir(parents=True)
            Image.new("RGB", (80, 80), "black").save(images / "synthetic.png")
            (labels / "synthetic.txt").write_text("0 0.5 0.5 0.5 0.5\n", encoding="utf-8")
        output = root / "reports"
        subprocess.run(
            [
                cli,
                "scan",
                str(dataset),
                "--quality",
                "--duplicates",
                "--leakage",
                "--annotations",
                "yolo",
                "--statistics",
                "--report-dir",
                str(output),
                "--report-format",
                "json",
            ],
            check=True,
        )
        report = json.loads((output / "audit.json").read_text(encoding="utf-8"))
        result = report["result"]
        summary = {
            "readable": result["summary"]["readable"],
            "exact_groups": result["duplicates"]["summary"]["exact_groups"],
            "leakage_findings": result["duplicates"]["summary"]["leakage_findings"],
            "valid_annotations": result["annotations"]["summary"]["valid_records"],
        }
        expected = {
            "readable": 2,
            "exact_groups": 1,
            "leakage_findings": 1,
            "valid_annotations": 2,
        }
        if summary != expected:
            raise RuntimeError(f"Unexpected synthetic audit counts: {summary}")
        if set(report["coverage"].values()) != {"complete"}:
            raise RuntimeError(f"Unexpected synthetic coverage: {report['coverage']}")
        print(json.dumps({"synthetic_only": True, **summary}, indent=2))


if __name__ == "__main__":
    main()
