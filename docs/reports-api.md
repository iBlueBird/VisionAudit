# Reports and local API

## Configuration and result contract

`visionaudit.audit.AuditConfig` is shared by the CLI and REST API.
Integrity inspection is always on; optional modules are enabled by providing a
typed configuration, and disabled by omitting it or setting it to null. Leakage
is an option inside the duplicate configuration. The existing `scan_dataset()`
and `scan --json` output remain unchanged.

```python
from visionaudit import AuditConfig, DuplicateConfig, QualityConfig, run_audit

config = AuditConfig(
    quality=QualityConfig(blur_threshold=80),
    duplicates=DuplicateConfig(leakage=True),
)
report = run_audit("./dataset", config)
print(report.coverage)
```

`AuditReport` JSON schema version `1.0` contains:

- `schema_version`, installed `visionaudit_version`, and `config` (including limits).
- `result`: the existing validated scanner result and enabled module results.
  This includes per-file integrity records and discovery issues, quality measurements
  and warnings, exact groups, direct near matches, cross-split evidence, annotation
  validation, and descriptive statistics as enabled.
- `coverage`: `disabled`, `complete`, or `incomplete` for each audit module.
- `limitations`: general interpretive limitations. Inspect individual error codes and
  module coverage for evidence of skipped or failed inspection.

Only the report envelope has the new schema version. No absolute dataset root,
source image, credential, machine identity or timestamp is included. Relative
filenames, hashes and class labels may contain private information: review before
sharing. There is no overall quality score. The original result remains deterministic
for unchanged files/configuration. Nonfinite quality/annotation measurements are
rejected by existing typed validators; unavailable values are null, not invented.

## Files and CSV columns

The CLI writes to a named directory outside the scanned tree. It rejects symlink
directory components, existing output files (including dangling links), and targets
inside the dataset. Each file is staged privately and published atomically via an
exclusive hard link on supporting local filesystems. On systems supporting
directory descriptors (including Linux), directory traversal, temporary files
and publication use no-follow, descriptor-relative operations. The destination
identity is checked again at publication and newly created files are private
(mode 0600 on POSIX). Other systems retain exclusive publication and path
rechecks, without the same descriptor protection. Do not rename or mutate the
dataset or destination tree during an audit/export. Publication is per file, not a
transaction over all outputs: if publication fails midway, already published files
may remain. Use a fresh directory to retry. Destination permissions and disk errors
return exit code 1. Unsafe configuration/path selection returns 2. Quality warnings
alone return success. When combined with `--json`, stdout remains legacy JSON.

| File | Contents |
| --- | --- |
| audit.json | Complete versioned report and typed evidence |
| audit.html | Offline summary, class count meter bars and limited findings tables |
| coverage.csv | Module, status |
| images.csv | Path, integrity status/reason/format/bytes, width/height, quality status, blur variance, brightness mean, contrast stddev, display dimensions, warning codes |
| discovery_issues.csv | Path, reason |
| duplicates.csv | Type, exact group number (one row per member), path, other path for near match, Hamming distance, splits |
| leakage.csv | Finding number, duplicate type, side, path, split, distance (one row per member, not Cartesian expansion) |
| annotation_issues.csv | Annotation path, image path, record index, issue kind, code |
| classes.csv | Class ID/name, object and image counts, proportion, underrepresentation flag |

Column headers are fixed in the package. Empty CSV fields indicate unavailable or
not applicable values. The UTF-8 CSV writer quotes commas, quotes and line breaks.
Text beginning with spreadsheet formula characters (including after whitespace)
or leading control/format characters (including repeated BOMs) get a protective apostrophe; JSON retains the
original text. Never assume arbitrary spreadsheet import settings are a security
sandbox. CSV covers the listed findings; JSON is the authoritative complete evidence.
HTML uses escaped text, embedded styling, no JavaScript/network resources or original
images. Each table and class visualization displays at most 100 rows with a
visible truncation label; cells longer than 1,024 characters are also marked as
truncated. The complete machine-readable export is JSON.

## Start and use the local API

Install `.[api]` (FastAPI and Uvicorn) and set a private ASCII
`VISIONAUDIT_TOKEN` 24–256 printable non-space characters long, ideally randomly generated:

```bash
python -m pip install -e ".[api]"
export VISIONAUDIT_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
visionaudit serve --dataset-root ./datasets --port 8000 --workers 1 --capacity 4
```

Do not commit the token. The shell variable is inherited by the server; send it as
`Authorization: Bearer <token>`, never in URL parameters. HTTP access logging is
disabled by the CLI. The allowed root is a real local directory; its symlink
components are rejected. The server binds only to IPv4 loopback. It validates
Host (localhost or 127.0.0.1 with the configured port) and rejects Origin values
other than the same configured loopback origins. Duplicate Host, Origin and
Authorization headers are rejected. API responses use no-store caching. Cross-origin access is not enabled. Do not forward
the port, use a public reverse proxy, or expose it on the internet.

| Method / endpoint | Result |
| --- | --- |
| GET /health | Liveness only; no token required |
| GET /openapi.json | OpenAPI documentation/schema; no token required |
| GET /api/v1/capabilities | Supported modules, limits and findings table names |
| POST /api/v1/audits | Submit job, return audit ID and queued state (202) |
| GET /api/v1/audits/{audit_id} | State, observed files, stage, sanitized error |
| GET /api/v1/audits/{audit_id}/results | Summary and report when response fits |
| GET /api/v1/audits/{audit_id}/findings | Bounded rows, columns and next offset |

All `/api/v1` endpoints require the bearer token. For example:

```bash
curl -H "Authorization: Bearer $VISIONAUDIT_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"dataset_path":"my-dataset","config":{"duplicates":{"leakage":true},"quality":{}}}' \
  http://127.0.0.1:8000/api/v1/audits
```

Use the actual returned ID:

```bash
AUDIT_ID=replace_with_returned_id
curl -H "Authorization: Bearer $VISIONAUDIT_TOKEN" \
  "http://127.0.0.1:8000/api/v1/audits/$AUDIT_ID"
curl -H "Authorization: Bearer $VISIONAUDIT_TOKEN" \
  "http://127.0.0.1:8000/api/v1/audits/$AUDIT_ID/results"
curl -H "Authorization: Bearer $VISIONAUDIT_TOKEN" \
  "http://127.0.0.1:8000/api/v1/audits/$AUDIT_ID/findings?table=duplicates&offset=0&limit=50"
```

Dataset paths must be relative to the configured root (`.` selects the root);
absolute paths, parent traversal, Windows-style absolute paths and symlink path
components are rejected. The configured root and submitted dataset directory identities are checked
before execution and again after scanning; a changed directory invalidates the
job. The engine independently retains discovery and annotation path protections,
including no-follow opens through directory components where supported. The configured root must be a dedicated dataset
directory, not a home directory or system root: the bearer token authorizes all
datasets under it. Use stable directories and a trusted local filesystem;
the checks do not make concurrently modified or hostile trees a security sandbox.

### Jobs, limits and failures

One local thread worker runs by default; `--workers 2` is an explicit option.
`--capacity` (default four, maximum eight) bounds queued, running and retained
terminal jobs combined. At capacity the oldest submitted terminal job is evicted;
if all jobs are active, new submissions return 429. No durable queue: jobs and
results disappear on process restart or lifespan shutdown. Shutdown waits for
running jobs and cancels queued jobs. Image inspection is serialized between
workers on Python implementations using global warning filters to preserve
Pillow's decompression-bomb safeguards; other audit stages may overlap. Observed
file count tracks regular files already processed and stage reports actual scanner
phase; a percentage or ETA is not estimated. Results are generated once per job,
not recomputed when polled.

API POST request bodies are capped at 64 KiB (including chunked requests), with
a 30-second body-read deadline. Image limits cannot exceed the
scanner defaults (25 MP, 64 MiB encoded file); annotation bytes per file cannot
exceed 16 MiB, and duplicate comparisons/matches cannot exceed 2 million/100,000.
Lower limits may be supplied. Report retention is limited to 16 MiB JSON per job;
larger jobs fail with `result_limit` rather than silently truncating evidence.
Serialized response bodies are limited to 2 MiB for report and findings payloads. For a larger
retained report the results endpoint returns a summary with `report_omitted: true`;
retrieve relevant finding tables by offset and limit (maximum 100 rows; next_offset
null at end). If a page exceeds the byte limit, reduce the page size (413).
For complete large machine-readable evidence use CLI export; API paginated tables
do not replace full JSON. The engine retains metadata in memory during the scan;
serialized size limits are not strict process-memory limits. No decoded images are
retained across records. Limits do not guarantee a runtime or memory ceiling on
every malformed codec or huge local dataset.

Invalid input returns 422, missing/invalid token 401, untrusted origin 403,
unknown/evicted ID 404, unavailable results 409, large request/page 413,
busy queue 429, unavailable job service 503. A slow POST body returns 408. Internal audit errors return a failed job with a generic error
code, not internal exceptions. No token or internal absolute path is included
in job results. The OpenAPI JSON is local and does not depend on external assets;
interactive documentation UI is intentionally not included.

Integrity coverage is incomplete for inaccessible or skipped image files and
uninspected discovery paths; a detected corrupt image alone is an observed finding,
not incomplete inspection. Path and directory identity checks detect many
filesystem replacements but do not make a hostile filesystem a sandbox: e.g.
concurrent rename-and-restore, hard links and mount aliases are not fully isolated.

The optional dashboard uses the same API through a loopback-only server proxy.
The findings endpoint additionally accepts `q` (case-insensitive text, maximum
200 characters), `filter_column` and `filter_value` (exact textual match; provide
both). Filtering precedes offset pagination, so results match across pages.
Dashboard-only tables `annotation_images`, `resolutions`, and `split_classes`
expose paginated existing evidence without altering the CSV export contract.
Results responses expose the audit configuration even when the full report is omitted.

The API is local-first; it is not a hardened internet-facing multi-tenant service.
No datasets, annotations, original images or reports are sent to external services.
