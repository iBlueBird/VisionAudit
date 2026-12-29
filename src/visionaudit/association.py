"""Optional offline association of a catalog identity with an existing audit report."""

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from pydantic import ValidationError

from visionaudit.audit import AuditReport

CATALOG_ROOT = "https://ibluebird.github.io/OpenDatasets/dataset/"
MAX_DESCRIPTOR_BYTES = 16 * 1024
MAX_ASSOCIATION_BYTES = 16 * 1024
MAX_REPORT_BYTES = 64 * 1024 * 1024
_DESCRIPTOR_KEYS = {
    "schema_version",
    "dataset_id",
    "dataset_slug",
    "catalog_version",
    "catalog_url",
}
_REPORT_KEYS = {
    "schema_version",
    "visionaudit_version",
    "config",
    "result",
    "coverage",
    "limitations",
}


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_value: str):
    raise ValueError("nonfinite JSON number")


def _read_regular(path: Path, limit: int) -> bytes:
    # The caller selects trusted, stable local files. Refuse special files and
    # symlinks; O_NONBLOCK also prevents a replaced FIFO from blocking on POSIX.
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("symlink paths are not supported")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= limit:
            raise ValueError("input must be a nonempty bounded regular file")
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if (
        len(raw) != before.st_size
        or len(raw) > limit
        or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    ):
        raise ValueError("input changed during reading")
    return raw


def _decode(raw: bytes) -> dict:
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_reject_constant
        )
    except (ValueError, RecursionError) as exc:
        raise ValueError("invalid bounded UTF-8 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("JSON object required")
    return value


def _canonical_json(value: dict) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def read_descriptor(path: Path) -> dict:
    data = _decode(_read_regular(path, MAX_DESCRIPTOR_BYTES))
    if set(data) != _DESCRIPTOR_KEYS or any(type(value) is not str for value in data.values()):
        raise ValueError("invalid OpenDatasets descriptor fields")
    slug = data["dataset_slug"]
    if (
        data["schema_version"] != "1.0"
        or re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]", data["dataset_id"]) is None
        or not 1 <= len(slug) <= 256
        or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) is None
        or re.fullmatch(r"[a-f0-9]{64}", data["catalog_version"]) is None
        or data["catalog_url"] != CATALOG_ROOT + slug + "/"
    ):
        raise ValueError("invalid OpenDatasets identity or schema version")
    return data


def make_association(descriptor: Path, report: Path) -> dict:
    """Validate inputs and bind exact report bytes to a user-supplied catalog identity."""
    identity = read_descriptor(descriptor)
    raw = _read_regular(report, MAX_REPORT_BYTES)
    payload = _decode(raw)
    if set(payload) != _REPORT_KEYS or payload["schema_version"] != "1.0":
        raise ValueError("use a full schema 1.0 VisionAudit audit.json export")
    try:
        evidence = AuditReport.model_validate(payload)
        # Reject noncanonical/coerced fields, including omitted configuration defaults.
        if _canonical_json(evidence.model_dump(mode="json")) != _canonical_json(payload):
            raise ValueError("report does not match canonical exported evidence")
    except (ValidationError, RecursionError) as exc:
        raise ValueError("invalid VisionAudit audit report") from exc
    if re.fullmatch(r"[0-9][0-9A-Za-z.+!-]{0,63}", evidence.visionaudit_version) is None:
        raise ValueError("invalid reported tool version")
    return {
        "schema_version": "1.0",
        "association_basis": "user_supplied_catalog_descriptor",
        "catalog": identity,
        "report": {
            "schema_version": evidence.schema_version,
            "visionaudit_version": evidence.visionaudit_version,
            "sha256": _sha256(raw),
            "bytes": len(raw),
            "configuration_sha256": _sha256(_canonical_json(payload["config"])),
            "coverage": evidence.coverage,
        },
    }


def write_association(descriptor: Path, report: Path, output: Path) -> None:
    """Create an exclusive, private sidecar; never overwrite input or existing output."""
    result = make_association(descriptor, report)
    if any(part.is_symlink() for part in (output, *output.parents)):
        raise ValueError("symlink output paths are not supported")
    if os.path.lexists(output):
        raise FileExistsError("association output already exists")
    encoded = _canonical_json(result) + b"\n"
    # Same-directory staging + exclusive hard link publication, matching the
    # report exporter. Output directory must already exist and be user-controlled.
    with tempfile.TemporaryDirectory(prefix=".visionaudit-association-", dir=output.parent) as d:
        temporary = Path(d) / "association.json"
        with temporary.open("xb") as stream:
            os.chmod(temporary, 0o600)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if any(part.is_symlink() for part in (output, *output.parents)):
            raise ValueError("symlink output paths are not supported")
        os.link(temporary, output)


def verify_association(descriptor: Path, report: Path, association: Path) -> None:
    """Compare saved association against independently retained descriptor and report."""
    existing = _decode(_read_regular(association, MAX_ASSOCIATION_BYTES))
    expected = make_association(descriptor, report)
    try:
        matches = _canonical_json(existing) == _canonical_json(expected)
    except RecursionError as exc:
        raise ValueError("invalid nested association JSON") from exc
    if not matches:
        raise ValueError("association, descriptor or audit report mismatch")
