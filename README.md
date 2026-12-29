# VisionAudit

**v1.0.0 release candidate · local-first**

**Inspect computer vision datasets before training.**

VisionAudit is an independent open-source toolkit by [BlueBird](https://github.com/iBlueBird).
VisionAudit scans local image dataset directories and reports basic metadata, file readability,
skipped paths, optional first-frame image quality measurements, and opt-in exact/heuristic
duplicate and cross-split leakage evidence, plus optional object detection annotation
validation and descriptive dataset statistics. It exports versioned JSON, CSV and offline
HTML reports and optionally runs an authenticated local REST API with an interactive Next.js dashboard.

For AI engineers, researchers and developers, checking files before training helps catch
corrupt inputs and avoid wasting compute on unreadable images.

## Optional OpenDatasets workflow

Discover datasets through [OpenDatasets](https://ibluebird.github.io/OpenDatasets/) and audit
appropriately authorized local copies with VisionAudit. Read the [local integration guide](docs/opendatasets-integration.md)
for supported formats, safe CLI examples and optional report/catalog identity association. Catalog
metadata is not evidence of actual dataset quality; no dataset download or upload is performed.

## Start here

- [Reproducible synthetic audit](docs/research-quickstart.md): run a tiny local YOLO audit and inspect evidence without downloading data.
- [Contributor guide](CONTRIBUTING.md) and [starter tasks](docs/community.md): choose a focused, testable contribution.
- [Citation guidance](docs/research-quickstart.md#citing-the-tool): cite the exact source revision and the original dataset separately.
- [Security and privacy policy](SECURITY.md): supported use, reporting and limitations.

## Requirements and installation

- Python 3.11+
- CPU only; no GPU, account or network access is required to scan local data.
- OpenCV (headless), NumPy, Pillow, Pydantic and Typer.

From a local checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## Scan a dataset

```bash
visionaudit --help
visionaudit --version
visionaudit scan path/to/dataset
visionaudit scan path/to/dataset --json > scan-report.json
visionaudit scan path/to/dataset --quality
visionaudit scan path/to/dataset --quality --json > quality-report.json
python -m visionaudit scan path/to/dataset --max-pixels 10000000
visionaudit scan path/to/dataset --max-file-bytes 33554432
```

Store reports outside the dataset being scanned. JSON contains dataset-relative paths and may
include private filenames: review it before sharing. The scan never uploads or modifies data,
sends telemetry, or calls external APIs.

Supported extensions (case-insensitive): JPEG, PNG, BMP, TIFF, WebP and GIF. The scanner checks
the detected format rather than assuming the suffix is accurate. It runs the format-specific Pillow verification method
and decodes the first frame/page; it is not an exhaustive multi-frame integrity validator.

Results include relative paths, lowercase extensions, file size in bytes, detected formats,
width and height where available, and one of four statuses:

| Status | Meaning |
| --- | --- |
| `readable` | Supported image passed verification and first-frame decode. |
| `unreadable` | Candidate could not be read or decoded. |
| `unsupported` | Unsupported extension or actual image format; not proof of corruption. |
| `skipped` | Resource limit exceeded or file changed during inspection; readability is unknown. |

The summary reports total regular files and image candidates (files with supported extensions,
even if they cannot be decoded). Ordinary non-image files are recorded as unsupported
without being opened. Symlinks within the selected root and non-regular paths are skipped and
represented as discovery issues; inaccessible subdirectories are also reported. Unix paths
that cannot be encoded as UTF-8 are skipped and shown in escaped form in discovery issues
so JSON remains valid. An explicitly
selected symlink root resolves to its target. An empty directory is a valid scan. CLI success
(exit 0) means the scan ran, not that all data is clean; invalid or inaccessible roots and
invalid arguments exit 2.

Images are processed sequentially. The default limits are 64 MiB of encoded file data (checked
before Pillow opens the file) and 25 million pixels per image (checked after format inspection,
before explicit pixel decode). Pillow's own decompression-bomb protection remains active.
Some codecs allocate resources while opening a file, so these limits are not a strict memory
ceiling. Verification and decoding use the same file handle, and observed file changes are
reported as skipped. Scan a stable local directory: this is not a snapshot or sandbox for
hostile or concurrently modified directory trees. The in-memory report grows with the number
of files, not the sum of decoded image sizes.

## Optional image quality analysis

Metadata-only scanning remains the default; VisionAudit imports its OpenCV/NumPy analysis
modules only when either optional image analysis is requested. Some Pillow versions import
NumPy internally even in metadata-only mode. Quality inspection reuses the already decoded
first frame (no additional file opens). The original image is not modified. Each measurement is
reported separately; VisionAudit does not calculate an overall quality score.

Measurements are derived from an 8-bit grayscale representation (Pillow luminance conversion).
For transparency, including palette transparency and premultiplied alpha, the image is
composited over neutral gray (intensity 128) before measurement. Fully transparent pixels
therefore do not depend on hidden RGB values. This compositing policy is an analysis convention, not an estimate of the original
scene. Higher-bit-depth imagery is converted to 8-bit without intensity-range normalization;
values outside the 8-bit range may clip, so defaults may be unsuitable for scientific or
medical images. Floating-point images containing NaN or infinity are marked as quality
analysis failures (`nonfinite_pixels`), without changing their independent readability status.

Quality resolution and aspect ratio use display-oriented dimensions. A valid remaining EXIF
orientation tag is read after decoding; tags 5–8 swap width and height without rotating or
copying the pixels. The symmetric Laplacian and global intensity statistics are invariant to
these right-angle rotations/reflections. If the decoder already applied orientation, those
dimensions are used as-is. The quality record exposes the remaining valid tag as
`exif_orientation` (null for absent/invalid/decoder-cleared tags). Original scanner metadata
is unchanged; absent or unrecognized orientation falls back to decoder dimensions.

| Metric | Measurement | Default warning policy | CLI option |
| --- | --- | --- | --- |
| Blur | Population variance of the OpenCV 3×3 Laplacian (`ksize=1`, default border) | Below 100 | `--blur-threshold` |
| Brightness | Mean grayscale intensity, 0–255 | Below 40 or above 215 | `--dark-threshold`, `--bright-threshold` |
| Contrast | Population standard deviation of grayscale intensity | Below 20 | `--contrast-threshold` |
| Resolution | Width, height and total pixels (width × height) | Width or height below 64 pixels | `--min-width`, `--min-height` |
| Aspect ratio | Width / height | Disabled by default | `--min-aspect-ratio`, `--max-aspect-ratio` |

Threshold equality does not trigger a warning. A blur variance depends on image resolution,
resampling, noise and content; an intentionally smooth or low-texture image can have low
variance without being out of focus. Likewise, dark, bright or unusual-aspect images may be
valid for the intended task. The defaults are starting heuristics, not validated universal
cutoffs. **Quality warnings mean potential problems to review, not instructions to delete.**

Example of a configurable policy:

```bash
visionaudit scan ./dataset --quality --json \
  --blur-threshold 80 --dark-threshold 30 --bright-threshold 230 \
  --contrast-threshold 15 --min-width 128 --min-height 128 \
  --min-aspect-ratio 0.25 --max-aspect-ratio 4
```

Threshold options require `--quality`. The brightness bounds must be ordered; all limits must
be finite and within their valid ranges. Portrait and landscape images are treated independently
by their width and height, without a default aspect-ratio restriction.

The quality fields are absent unless quality analysis is enabled; the base JSON fields remain unchanged. With quality enabled, it
adds `quality_config` (effective thresholds), `quality_records` (measured values, heuristic
warning codes and thresholds, or analysis failure) and `quality_summary` (analyzed, failed,
image candidates not attempted, images with warnings, warning count and per-code counts).
Corrupted, unsupported and resource-limited candidates remain in the base integrity report
without quality measurements; ordinary non-image sidecars are not counted as image candidates.
A failed quality measurement is separate from image readability. Numerical non-finite backend
results are failures; the scanner continues inspecting subsequent files instead of reporting
invalid values or reclassifying the source as unreadable. The quality summary's
`not_analyzed` counts unattempted image candidates, not failed analyses or sidecars.

The default 64 MiB/25 MP resource protections remain in effect. Quality mode borrows an
existing 8-bit grayscale plane when possible and otherwise converts a single image; temporary
alpha conversion buffers are released before allocating the 32-bit Laplacian. Float-mode pixel
validation also uses temporary array memory. Quality mode is more memory- and CPU-intensive
than metadata-only mode; lower the pixel limit on constrained machines if necessary.
Only measurements, warnings and metadata are retained, not decoded pixels.

## Optional duplicate detection and split leakage

```bash
visionaudit scan ./dataset --duplicates
visionaudit scan ./dataset --duplicates --json
visionaudit scan ./dataset --duplicates --quality
visionaudit scan ./dataset --duplicates --leakage --json
```

Duplicate analysis is opt-in and can run with or without quality analysis. It hashes only
successfully decoded, readable image candidates, while unsupported files, corrupt images and
resource-limited candidates remain in the integrity report and are explicitly counted as
excluded candidates. The SHA-256 hash reads the original bytes in at most 1 MiB chunks from
the same open file used for verification/decoding. It rechecks the file-size limit while
reading. Byte-identical images are grouped by their SHA-256 digest, regardless of directory
or filename; `duplicate_count` means redundant members beyond the first. Groups include all
member paths, split assignments, per-split counts and whether they cross known splits.
An exact digest match is evidence of identical bytes, not necessarily an error in dataset design.

**Perceptual hash (pHash):** reuse the same loaded image and the Step 2 grayscale, orientation,
and neutral-gray transparency policy. Apply any remaining EXIF rotation/reflection to the
grayscale plane, then resize to a 32×32 luminance thumbnail with LANCZOS. Orienting before
resampling prevents rounding differences between an EXIF-oriented image and an equivalent
physically oriented image. Images requiring an orientation transform use one extra grayscale
buffer, released after thumbnail creation.
OpenCV computes its 2-D DCT.
Take the low-frequency 8×8 block excluding the DC coefficient; round the 63 AC coefficients to
four decimal places to stabilize tiny floating-point residues, and set one bit per coefficient
strictly greater than the median. Store the resulting 63-bit value as 16 lowercase hex digits
with a zero leading high bit. Hamming distance is the number of bits that differ (XOR bit count).
The default near-match threshold is 8 (inclusive, configurable 0–63).

pHash records direct **heuristic** pairs with both hashes and actual Hamming distance; identical
SHA-256 pairs are excluded from near results because they already appear in exact groups.
A distance of zero does not prove pixel equality. No transitive near-duplicate groups are
inferred: if A matches B and B matches C, A–C is reported only when its own distance meets the
threshold. Low-texture, similar-composition and flat images may collide. Cropping, viewpoint
changes, rotations without orientation tags, or content changes may cause missed matches.
For example, entirely black and entirely white images can have the same DC-free pHash despite
being visually different; their distinct SHA-256 hashes are not an exact duplicate group.
These warnings require human review; they are not semantic similarity or deletion decisions.

### Split configuration and leakage

```bash
visionaudit scan ./dataset --duplicates --leakage --json \
  --train-prefix data/training --train-prefix archive/train \
  --validation-prefix data/validation --test-prefix holdout --no-auto-splits
```

Prefixes identify relative directories, not filename substrings. They are repeatable. Different
splits cannot have equal or overlapping prefixes (ancestor/descendant); absolute paths and
parent traversal are rejected. Explicit prefixes are case-sensitive and match whole directory
components; they take priority. By default, unassigned paths
are checked for directory components named train/training, val/valid/validation or test/testing
(case-insensitive). Distinct conflicting split names in the directory path are marked ambiguous
and remain unknown. Use `--no-auto-splits` for explicit assignments only. No filenames are
used for split inference.

`--leakage` requires `--duplicates`. It reports train–validation, train–test and validation–test
evidence separately. Exact leakage findings group the affected members of a shared SHA-256
digest by each pair of known splits; one grouped finding represents all byte-identical cross
pairs without expanding their Cartesian product. Near leakage findings contain a single direct
pair with both pHashes and Hamming distance. Within-split duplicates and unknown/ambiguous
assignments are not cross-split leakage findings. A finding identifies potential overlap, not
proof that a model was trained or evaluated on those files. Overlap involving unassigned data,
semantic equivalents and unrelated leakage mechanisms may be missed.

### Search limits and coverage

```bash
visionaudit scan ./dataset --duplicates --hamming-threshold 6 \
  --max-comparisons 2000000 --max-matches 100000 --json
```

Near search indexes distinct pHashes in a BK-tree (Hamming metric). Triangle inequality prunes
child branches outside the query radius. Equal pHashes share a bucket, with SHA-256 digest
subgroups so identical-byte groups do not generate quadratic exact pairs. The search is
deterministic and returns every direct match within the configured threshold unless a limit
is reached.

Default limits are 2,000,000 distance comparisons (including BK-tree insertion) and 100,000
near-match records. If either limit is exhausted before the work finishes, the report includes
the partial evidence, an explicit `search.complete=false` and the relevant `limit_reason`.
Exact groups are still generated independently. No result is silently truncated. For N readable
images, U distinct pHashes and M emitted pairs, index and hash storage is O(N+U), output storage
O(M), and worst-case Hamming index work is O(U²); dense pair expansion can also be O(N²).
The explicit budgets bound index distance comparisons and emitted near pairs, not a guarantee
of overall runtime on every dataset (discovery, hashing, validation and output also cost time).
Creating pHashes requires image decode/thumbnail work per image. No decoded images are retained
across files, and hashing never uploads data or hashes.

When enabled, JSON adds a `duplicates` object with configuration, per-image hashes and
independent hash errors, exact groups, direct near matches, split leakage findings, search
status and summary. Metadata-only and quality-only JSON keep their prior fields. `analysis_complete`
is false if any candidate is excluded, a hash fails, near search is limited, or discovery records
any skipped/uninspected path (including intentionally skipped links). `leakage_complete` additionally
requires known split assignments when leakage is requested, and is null otherwise.
`search.complete` separately describes whether the near-hash search finished within the limits,
not whether all filesystem paths were inspected. Unknown assignments and skipped paths are
never evidence of no leakage. The summary includes the discovery issue count. Non-finite float
image data may fail pHash while still permitting exact SHA-256 evidence.

## Optional object detection annotation validation

```bash
visionaudit scan ./dataset --annotations yolo
visionaudit scan ./dataset --annotations yolo --class-file classes.txt --statistics --json
visionaudit scan ./dataset --annotations coco --annotation-file annotations.json --statistics
visionaudit scan ./dataset --quality --duplicates --annotations yolo --statistics
```

Choose `--annotations yolo` or `--annotations coco` explicitly. Only axis-aligned detection boxes
are validated: no segmentation, polygons, pose estimation, oriented boxes or semantic accuracy
checks. Annotation validation never corrects, moves or deletes the original files.

### YOLO

Default directory mapping:

```text
dataset/
├── images/
│   ├── train/scene/frame.jpg
│   └── test/background.png
├── labels/
│   ├── train/scene/frame.txt
│   └── test/background.txt
└── classes.txt  # optional, one class name per line, ID starts at 0
```

Each nonblank line must contain exactly five fields: nonnegative integer class ID, normalized
center X, center Y, width and height. Numeric coordinates must be finite, centers strictly between 0 and 1 for positive-area boxes, dimensions positive and no
greater than one, and all derived edges inside the normalized image. Only a few
floating-point ULPs are tolerated for edge roundoff; even tiny positive boxes cannot
start outside the frame. Repeated identical numeric
records after the first valid record are invalid. Extra numeric fields are unsupported
rather than guessed as another annotation format. An inspected empty/whitespace-only label
is a valid background image. Missing files, orphan labels, and ambiguous stems (e.g.
`foo.jpg` and `foo.png` sharing one label path) are explicitly reported. The full nested
relative stem must match; no basename guessing.

Use `--image-dir pictures --label-dir labels` to change the mapping. The optional
`--class-file classes.txt` is a dataset-relative UTF-8 text file, one name per ID, starting at
zero; nonempty lines are required to avoid silently shifting IDs. A missing or invalid mapping
is reported as incomplete coverage; without a mapping, class IDs are checked for syntax and
nonnegativity but not against unseen classes. Label extensions are case-insensitive, while
relative stems are case-sensitive.

### COCO

Select your dataset-relative JSON manifest via `--annotation-file annotations.json`;
`--image-dir images` is the default for resolving each declared `file_name`. Use
`--image-dir .` when the manifest references images relative to the dataset root.
The manifest must contain `images`, `annotations` and `categories` arrays. Image IDs,
annotation IDs and category IDs must be nonnegative integers and unique in each namespace;
category IDs need not be contiguous. Image references must be unique, safe relative paths,
with positive integer dimensions matching the selected decoded canvas. Category names
must be nonblank UTF-8-encodable strings. Missing images,
duplicate IDs or filenames, malformed fields and invalid references are reported.
A box must be four finite numeric values in absolute pixels: top-left X, top-left Y, width,
height. The origin must be nonnegative, dimensions positive, and the box must fit the
selected image (only a few floating-point ULPs for normalized edge roundoff). Repeated equivalent valid records are
reported, and neither invalid nor duplicate records inflate valid-object counts.
A segmentation or pose record without a bbox is unsupported; when a bbox is present,
only its axis-aligned geometry is inspected.

Images declared unambiguously with no records and matching dimensions are background;
files absent from the manifest are missing annotations. Records for unavailable or
dimension-mismatched images are skipped when geometry cannot be checked. Malformed
records with no resolvable image still appear in the global record/issue counts.

### Canvas conventions and safety

`--annotation-orientation decoded` (default) validates against the actual decoder's
post-load width/height. `--annotation-orientation display` uses the same remaining EXIF
axis-swap rule as quality analysis (including already-oriented decoder output). Choose
the convention used when labels were created. No bounding box coordinates are transformed.
COCO's declared width/height must match the chosen canvas before box boundaries are used;
YOLO's normalized bounds do not depend on absolute resolution.

The default annotation file cap is 16 MiB per label, class file or COCO manifest, adjustable
with `--annotation-max-bytes`. Files are read locally only, with bounded reads, symlink and
nonregular-file checks, safe dataset-relative paths, and observed file-change detection.
Absolute/escaping references and symlink targets are rejected. As elsewhere, scan a stable
directory; these checks are not a sandbox for adversarial concurrent path replacements.
COCO JSON is parsed as a bounded single manifest; large manifests may still require
substantial memory. If a file cannot be read, record counts inside that file are unknown,
not fabricated as zero. Skipped records with known indices are counted separately from
invalid records. Geometric validity **does not** prove that a box accurately describes
the object or class depicted.

## Optional dataset statistics

```bash
visionaudit scan ./dataset --statistics --json
visionaudit scan ./dataset --annotations yolo --statistics --class-file classes.txt \
  --min-class-objects 10 --min-class-proportion 0.01 --json
visionaudit scan ./dataset --annotations coco --annotation-file annotations.json \
  --statistics --train-prefix images/train --validation-prefix images/val \
  --test-prefix images/test --no-auto-splits --json
```

Without annotations, statistics contain only discovered image candidate/readable counts,
readable resolution histogram and per-split image counts. The default statistics image
scope is the dataset root (override `--image-dir`); with annotations, its configured
image directory is used. A nonexistent, inaccessible or unsafe configured scope is
reported as incomplete via `scope_issue`, not mistaken for an empty inspected directory. Statistics and duplicate/leakage modes reuse the same explicit
or automatic split mapping. Unknown or ambiguous split assignments contribute to the
unknown bucket and never imply cross-split leakage.

With annotation validation, an annotated image has at least one valid object; an inspected
empty image is background. Missing and uninspected images have null per-image object
counts, not zero. An image may have both valid and invalid records; valid-object counts
include only independently accepted first occurrences. Partial images have unsupported
or skipped records. A global issue may not have a resolvable image. Coverage flags must
be considered before interpreting counts.

- **Class frequencies:** valid object counts, distinct images containing each class, and
  proportion of all valid objects. Known zero-count classes are included only if a valid
  mapping is available; otherwise only observed valid classes are assumed to exist.
- **Imbalance:** minority/majority valid-object counts and majority/minority ratio. The ratio
  is undefined (null) when the minority count is zero or no classes are known. A class is
  flagged when its valid-object count is below `--min-class-objects` (default 10) or its
  overall object proportion is below `--min-class-proportion` (default 0.01). Equal values
  are not warnings. Proportions are null when the denominator is zero.
- **Bounding box sizes:** fraction of canvas area, with small <0.01, medium 0.01–<0.10 and
  large ≥0.10 (a few ULPs of rounding at a boundary are treated as equality). These are
descriptive bins, not universal quality categories.
- **Per split:** image/readable counts, valid object counts, distinct image/object counts
  by class, class proportions and differences from overall valid-object proportions.
  Missing known classes are reported only for known splits with
  complete, valid class evidence; `class_coverage_complete` identifies that condition.
  Missing, invalid, unsupported or uninspected annotations in a split make its missing-class
  list null rather than assuming absent objects. Unassigned global issues and discovery
  issues conservatively prevent confirmed missing-class results. Unknown mapping/split
  also produces null missing-class information. Empty splits have null proportions.

The imbalance indicators are informational heuristics, not requests to rebalance or augment
data. Counts reflect the inspected valid subset and may be incomplete. Optional JSON fields
are `annotations` and `statistics`; previous modes retain their existing schema and behavior.

## Python API

```python
from visionaudit import (
    AnnotationConfig,
    DuplicateConfig,
    QualityConfig,
    SplitConfig,
    StatisticsConfig,
    scan_dataset,
)

result = scan_dataset("path/to/dataset")
print(result.summary)

quality_result = scan_dataset("path/to/dataset", quality=QualityConfig(blur_threshold=80))
print(quality_result.model_dump_json(indent=2))

duplicates = scan_dataset(
    "path/to/dataset",
    duplicates=DuplicateConfig(hamming_threshold=6, splits=SplitConfig(), leakage=True),
)
print(duplicates.model_dump_json(indent=2))

annotations = scan_dataset(
    "path/to/dataset", annotations=AnnotationConfig(format="yolo"), statistics=StatisticsConfig()
)
print(annotations.model_dump_json(indent=2))
```

## Audit reports (Step 5)

The existing terminal and `--json` scan modes are unchanged. Use `--report-dir` to
write a versioned report alongside the existing output, keeping the report directory
**outside** the input dataset. By default this writes all three formats; repeat
`--report-format` to select specific formats:

```bash
visionaudit scan ./dataset --quality --duplicates --leakage --statistics --report-dir ./reports
visionaudit scan ./dataset --annotations yolo --statistics --report-dir ./labels-audit
visionaudit scan ./dataset --quality --report-dir ./json-only --report-format json
visionaudit scan ./dataset --report-dir ./tables --report-format csv --report-format html
```

Outputs are described in [Report and API reference](docs/reports-api.md).
Reports carry module coverage states (disabled, complete or incomplete), configuration,
version and original typed evidence. A complete analysis with zero findings is distinct
from a disabled module or incomplete analysis. Completion describes inspection, not dataset
quality. No arbitrary overall quality score is calculated. HTML is offline and limits each
table to 100 rows; JSON preserves the full result.

### Local REST API (optional)

```bash
python -m pip install -e ".[api]"
export VISIONAUDIT_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
visionaudit serve --dataset-root ./datasets
```

The server listens only on `127.0.0.1:8000`. Keep the token private. The API is
for trusted local use, not public hosting or multi-user deployment. It requires explicitly
configured dataset root and uses only relative dataset paths beneath that root.
All audit and capability endpoints require a bearer token. The OpenAPI schema is available at
`http://127.0.0.1:8000/openapi.json`; there are no externally hosted documentation assets.

```bash
curl http://127.0.0.1:8000/health
curl -H "Authorization: Bearer $VISIONAUDIT_TOKEN"   -H "Content-Type: application/json"   -d '{"dataset_path":"my-dataset","config":{"quality":{},"statistics":{}}}'   http://127.0.0.1:8000/api/v1/audits
```

Use the returned audit ID to poll status, retrieve the report and paginate findings.
Queued/running/completed/failed states include observed regular-file count and actual
processing stage, not estimated percentages. One job runs at a time by default; up to four
jobs are retained in process memory. A restart clears jobs. No dataset uploads, external
network calls, databases or accounts are necessary.

See [Report and API reference](docs/reports-api.md) for endpoints, limits and security details.

## Interactive local dashboard

The optional dashboard provides the same audit engine with a responsive UI, live job
state, paginated and searchable findings, charts from actual measurements, and JSON
report download when the report fits API limits. It does not accept dataset uploads
or provide a universal dataset quality score.

Requires Node.js 22.18+ and npm, in addition to the Python API dependencies.
Use two terminals with the **same** private token. Create a private, ignored environment file once:

```bash
# Terminal 1: backend (from repository root)
python -m pip install -e ".[api]"
mkdir -p datasets
(umask 077; set -C; python -c 'import secrets; print("VISIONAUDIT_TOKEN=" + secrets.token_urlsafe(32))' > dashboard/.env.local)
set -a; . dashboard/.env.local; set +a
visionaudit serve --dataset-root ./datasets
```

In terminal 2, Next.js loads the same private token from the ignored environment file:

```bash
cd dashboard
npm ci
npm run build
npm start
```

Open `http://127.0.0.1:3000`, select **New Audit**, enter a dataset-relative path,
enable desired modules, and run the audit. Both processes bind to loopback.
See the [Dashboard guide](docs/dashboard.md) for the complete workflow, testing and
security configuration. See the [Changelog](CHANGELOG.md) for planned v1.0 features.

## Architecture

```text
VisionAudit/
├── .github/workflows/ci.yml
├── src/visionaudit/
│   ├── __init__.py
│   ├── __main__.py
│   ├── api.py
│   ├── audit.py
│   ├── annotation_models.py
│   ├── annotations.py
│   ├── cli.py
│   ├── discovery.py
│   ├── duplicate_models.py
│   ├── duplicates.py
│   ├── extended_models.py
│   ├── image_geometry.py
│   ├── models.py
│   ├── quality.py
│   ├── quality_models.py
│   ├── reports.py
│   ├── scanner.py
│   └── statistics.py
├── tests/
│   ├── test_api.py
│   ├── test_reports.py
│   ├── test_annotations.py
│   ├── test_cli.py
│   ├── test_duplicates.py
│   ├── test_models.py
│   ├── test_quality.py
│   ├── test_scanner.py
│   └── test_statistics.py
├── dashboard/                  # Next.js app, server proxy, tests, lockfile
├── docs/                       # dashboard and report/API reference
├── CHANGELOG.md
├── pyproject.toml
├── LICENSE
└── README.md
```

Discovery enumerates regular files; the scanner uses Pillow for metadata, verification and
decoding. The optional quality module analyzes already decoded images using OpenCV and NumPy;
Pydantic defines scanner, quality and duplicate result models; the duplicate module hashes the
same loaded images and builds deterministic exact groups and a Hamming index. Typer exposes the
CLI. The audit module validates shared configuration and wraps the existing scan result.
Reports and the optional API consume the same result without re-running the engine.
No dataset pixels are retained in result models.

## Development

```bash
python -m pip install -e ".[dev,api]"
ruff check .
ruff format --check .
python -m pytest
python -m build
```

Tests create synthetic images in temporary directories. CI runs lint, formatting, tests, CLI
smoke checks and packaging on supported Python versions.

## Roadmap (planned, not implemented)

- Expanded dataset statistics and quality reporting.
- Expanded annotation formats and descriptive statistics.
- Expanded dataset integrity checks.
- Additional annotation formats and audit modules based on community feedback.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, test commands,
maintainer review and evidence requirements; use the [community guide](docs/community.md)
for proposed starter tasks. Report vulnerabilities according to [SECURITY.md](SECURITY.md),
not in public issues. Do not attach private datasets or reports containing identifying filenames.

## License

MIT — see [LICENSE](LICENSE).
