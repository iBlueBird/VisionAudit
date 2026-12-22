"""Typed result contract, invalid data rejection and JSON round trips."""

import json

import pytest
from pydantic import ValidationError

from visionaudit.models import FileStatus, ImageRecord, RecordReason, ScanResult, ScanSummary


def valid_metadata() -> dict:
    return {
        "relative_path": "images/test.png",
        "extension": ".png",
        "format": "PNG",
        "width": 32,
        "height": 48,
        "size_bytes": 101,
        "status": FileStatus.READABLE,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"width": 0},
        {"height": -1},
        {"height": None},
        {"size_bytes": -1},
        {"size_bytes": None},
        {"format": None},
        {"relative_path": "/absolute/path.png"},
        {"relative_path": "../outside.png"},
        {"relative_path": "bad-\udcff.png"},
        {"reason": RecordReason.DECODE_FAILED},
        {"status": "not_a_status"},
        {"status": FileStatus.UNREADABLE},
    ],
)
def test_invalid_image_record_rejected(change):
    with pytest.raises(ValidationError):
        ImageRecord.model_validate(valid_metadata() | change)


def test_serialization_and_derived_counts():
    record = ImageRecord.model_validate(valid_metadata())
    result = ScanResult(records=(record,))
    data = json.loads(result.model_dump_json())
    assert data["records"][0]["readable"] is True
    assert data["records"][0]["size_bytes"] == 101
    assert data["summary"]["image_candidates"] == 1
    assert data["summary"]["readable"] == 1
    assert ScanResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError):
        record.width = 0


def test_summary_disallows_inconsistent_counts():
    with pytest.raises(ValidationError):
        ScanSummary(
            total_files=5,
            image_candidates=2,
            readable=1,
            unreadable=0,
            unsupported=1,
            skipped=0,
            discovery_issues=0,
        )
