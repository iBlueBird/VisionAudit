# VisionAudit

**Inspect computer vision datasets before training.**

VisionAudit is an independent open-source toolkit by [BlueBird](https://github.com/iBlueBird).
VisionAudit scans local image dataset directories and reports basic metadata, file readability,
skipped paths, optional first-frame image quality measurements, and opt-in exact/heuristic
duplicate and cross-split leakage evidence. More advanced audits are planned.

For AI engineers, researchers and developers, checking files before training helps catch
corrupt inputs and avoid wasting compute on unreadable images.

## Requirements and installation

- Python 3.11+
- CPU only; no GPU, account or network access is required to scan local data.
- OpenCV (headless), NumPy, Pillow, Pydantic and Typer.

From a local checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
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

## Python API

```python
from visionaudit import DuplicateConfig, QualityConfig, SplitConfig, scan_dataset

result = scan_dataset("path/to/dataset")
print(result.summary)

quality_result = scan_dataset("path/to/dataset", quality=QualityConfig(blur_threshold=80))
print(quality_result.model_dump_json(indent=2))

duplicates = scan_dataset(
    "path/to/dataset",
    duplicates=DuplicateConfig(hamming_threshold=6, splits=SplitConfig(), leakage=True),
)
print(duplicates.model_dump_json(indent=2))
```

## Architecture

```text
VisionAudit/
├── .github/workflows/ci.yml
├── src/visionaudit/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── discovery.py
│   ├── duplicate_models.py
│   ├── duplicates.py
│   ├── models.py
│   ├── quality.py
│   ├── quality_models.py
│   └── scanner.py
├── tests/
│   ├── test_cli.py
│   ├── test_duplicates.py
│   ├── test_models.py
│   ├── test_quality.py
│   └── test_scanner.py
├── pyproject.toml
├── LICENSE
└── README.md
```

Discovery enumerates regular files; the scanner uses Pillow for metadata, verification and
decoding. The optional quality module analyzes already decoded images using OpenCV and NumPy;
Pydantic defines scanner, quality and duplicate result models; the duplicate module hashes the
same loaded images and builds deterministic exact groups and a Hamming index. Typer exposes the
CLI. No dataset pixels are retained in result models.

## Development

```bash
ruff check .
ruff format --check .
python -m pytest
python -m build
```

Tests create synthetic images in temporary directories. CI runs lint, formatting, tests, CLI
smoke checks and packaging on supported Python versions.

## Roadmap (planned, not implemented)

- Expanded dataset statistics and quality reporting.
- Class imbalance checks and expanded leakage analysis.
- Annotation validation and dataset integrity checks.
- Dataset-level audit reports, followed by a possible dashboard/API.

## Contributing

Contributions are welcome: open an issue to discuss a reproducible bug or proposed change,
use synthetic images in tests, and run lint and tests before opening a pull request.
Do not attach private datasets or reports containing identifying filenames.

## License

MIT — see [LICENSE](LICENSE).
