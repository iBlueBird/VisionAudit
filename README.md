# VisionAudit

**Inspect computer vision datasets before training.**

VisionAudit is an independent open-source toolkit by [BlueBird](https://github.com/iBlueBird).
VisionAudit scans local image dataset directories and reports basic metadata, file readability,
skipped paths, and optional first-frame image quality measurements. Advanced audits are planned.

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

Metadata-only scanning remains the default; VisionAudit imports its OpenCV/NumPy quality
module only when readable images are actually analyzed with `--quality`. Some Pillow versions
import NumPy internally even in metadata-only mode. Quality inspection reuses the already decoded first
frame (no additional file opens). The original image is not modified. Each measurement is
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

The normal JSON report remains unchanged when quality is disabled. With quality enabled, it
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

## Python API

```python
from visionaudit import QualityConfig, scan_dataset

result = scan_dataset("path/to/dataset")
print(result.summary)

quality_result = scan_dataset("path/to/dataset", quality=QualityConfig(blur_threshold=80))
print(quality_result.model_dump_json(indent=2))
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
│   ├── models.py
│   ├── quality.py
│   ├── quality_models.py
│   └── scanner.py
├── tests/
│   ├── test_cli.py
│   ├── test_models.py
│   ├── test_quality.py
│   └── test_scanner.py
├── pyproject.toml
├── LICENSE
└── README.md
```

Discovery enumerates regular files; the scanner uses Pillow for metadata, verification and
decoding. The optional quality module analyzes already decoded images using OpenCV and NumPy;
Pydantic defines both scanner and quality result models, and Typer exposes the CLI. No dataset
pixels are retained in result models.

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
- Duplicate and near-duplicate detection.
- Train-test leakage and class imbalance checks.
- Annotation validation and dataset integrity checks.
- Dataset-level audit reports, followed by a possible dashboard/API.

## Contributing

Contributions are welcome: open an issue to discuss a reproducible bug or proposed change,
use synthetic images in tests, and run lint and tests before opening a pull request.
Do not attach private datasets or reports containing identifying filenames.

## License

MIT — see [LICENSE](LICENSE).
