# VisionAudit

**Inspect computer vision datasets before training.**

VisionAudit is an independent open-source toolkit by [BlueBird](https://github.com/iBlueBird).
Its initial foundation scans local image dataset directories and reports basic metadata, file
readability and skipped paths. It does not yet implement advanced quality audits.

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

## Python API

```python
from visionaudit import scan_dataset

result = scan_dataset("path/to/dataset")
print(result.summary)
print(result.model_dump_json(indent=2))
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
│   └── scanner.py
├── tests/
│   ├── test_cli.py
│   ├── test_models.py
│   └── test_scanner.py
├── pyproject.toml
├── LICENSE
└── README.md
```

Discovery enumerates regular files; the scanner uses Pillow for actual metadata, verification
and decoding; Pydantic defines result records and derived counts, and Typer exposes the CLI.
OpenCV and NumPy are foundation dependencies for planned pixel-level audits, not additional
decoders in Step 1. No dataset pixels are retained in result models.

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

- Image quality checks and dataset statistics.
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
