# Optional OpenDatasets integration

[OpenDatasets](https://ibluebird.github.io/OpenDatasets/) is BlueBird's metadata catalog;
[VisionAudit](https://github.com/iBlueBird/VisionAudit) is a separate local image-dataset auditor.
Catalog verification describes **metadata and source references**, not image quality, annotation
correctness or the absence of leakage in actual downloaded data. Neither project automatically
obtains, uploads or redistributes a dataset as part of this workflow.

## Setup and local audit

Use a trusted local directory containing an appropriately authorized copy of a dataset. Review the
source's license, access restrictions and intended use first. Some catalog entries are non-image
formats (video, DICOM, arrays, serialized records); VisionAudit does not decode those as image
candidates. Supported image extensions (case-insensitive): JPEG, PNG, BMP, TIFF, WebP and GIF;
verification and measurements inspect only the first frame/page. File integrity, heuristic quality,
and duplicate/leakage evidence are not scientific, clinical or quality certification.

Install from a reviewed VisionAudit checkout (the new association subcommands require a checkout
containing this integration; do not assume an already installed 1.0.0 supports them):

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
visionaudit --help
visionaudit --version
```

Find a supported computer-vision dataset on OpenDatasets, open the dataset detail page, and export
its `opendatasets-audit.json` descriptor when available. Verify that you obtained the same dataset
edition/subset described by the catalog. Acquisition and local extraction remain your responsibility.
Choose a report directory **outside** the dataset; the auditor never modifies the dataset.

```bash
visionaudit scan path/to/dataset --quality --duplicates --leakage --statistics \
  --report-dir path/to/audit-output --report-format json
```

For object-detection data already in a supported directory layout, select the actual annotation
format and paths (these are illustrative placeholders, not dataset-specific promises):

```bash
visionaudit scan path/to/dataset --quality --duplicates --leakage --statistics \
  --annotations yolo --image-dir images --label-dir labels \
  --report-dir path/to/yolo-output --report-format json
visionaudit scan path/to/dataset --quality --duplicates --leakage --statistics \
  --annotations coco --image-dir images --annotation-file annotations.json \
  --report-dir path/to/coco-output --report-format json
```

YOLO detection labels are normalized bounding boxes; COCO uses image/category IDs and box pixel
coordinates. Segmentation masks, keypoints, classification labels and arbitrary custom annotation
formats are not validated by these object-detection checks. The default coordinate canvas is
`decoded`; see the [annotation guide in the README](../README.md) for EXIF orientation,
coverage and split configuration. For a nonstandard split layout use `--train-prefix`,
`--validation-prefix`, `--test-prefix` and `--no-auto-splits`, as appropriate. Leakage requires
`--duplicates`. Duplicate pHash matches and quality thresholds are heuristics; inspect candidates
manually. Audit completion and successful exit status are **not** a statement that a dataset is clean.
See `audit.json` for coverage and resource limit indications before drawing conclusions.

## Associate the report locally (optional)

If both projects support the integration, retain the catalog descriptor alongside the report
**outside** your dataset. The `--report-dir ... --report-format json` command produces the full
versioned `audit.json`, which is required. A legacy `--json` console dump is not a full audit report.
Run these new commands on a trusted, stable local filesystem; the output directory must exist.

```bash
visionaudit associate --descriptor opendatasets-audit.json \
  --report path/to/audit-output/audit.json \
  --output path/to/audit-output/association.json
visionaudit verify-association --descriptor opendatasets-audit.json \
  --report path/to/audit-output/audit.json \
  --association path/to/audit-output/association.json
```

The descriptor is a narrowly validated JSON object with exactly the following string fields:
`schema_version` (`1.0`), `dataset_id` (canonical identity), `dataset_slug` (canonical slug),
`catalog_version` (64 lowercase hexadecimal characters), and `catalog_url` (exact OpenDatasets
canonical detail URL `https://ibluebird.github.io/OpenDatasets/dataset/<slug>/`). No extra fields,
URLs, paths, or credentials are interpreted. The descriptor is **not** a dataset download request.

The sidecar schema version `1.0` records the supplied descriptor, explicit association provenance
(`user_supplied_catalog_descriptor`), full-report schema and reported VisionAudit version, byte
count, SHA-256 of exact UTF-8 report bytes, module coverage, and SHA-256 of the audit configuration
(serialized with sorted keys, compact separators, ASCII escaping, and no NaN). The full original
report retains the actual configuration and evidence; preserve it with the descriptor and sidecar.
The sidecar intentionally does **not** include raw filenames, dataset paths, split/annotation paths,
individual findings, image bytes or resource URLs beyond the fixed catalog identity URL. Inspect
all three files yourself before any sharing; even identity and coverage may be sensitive.

The commands reject duplicate JSON keys, non-finite values, malformed identities, unsupported
schema versions, legacy/raw reports, oversized files, non-regular files, symlink paths and existing
output files. Descriptor and sidecar limits are 16 KiB each; full report limit is **64 MiB**. Larger
reports can still be used independently in VisionAudit, but this optional association does not
silently truncate evidence. The tool validates the full report with the existing `AuditReport`
model. Inputs are user-selected local files, and no HTTP, browser, external service, automatic
download or upload is invoked. Output uses exclusive local publication; concurrent filesystem
changes are outside the supported model. On verification, both retained descriptor and report are
required: exact bytes must match, so even reformatting the report changes its digest. A hash is
an integrity check, not a signature, proof of authenticity, proof of correct dataset identity,
proof of a current catalog version or proof that an audit actually ran on the described dataset.
Reassociation after a real audit must use the correct identity and a new sidecar; preserve previous
results for reproducibility. No remote URL or supplied catalog version is contacted or revalidated.

## Troubleshooting and reproducibility

- Unknown `associate` command: install from a reviewed checkout with this feature; ordinary scan
  still works without it. Keep projects independently usable.
- Invalid inputs: confirm full exported `audit.json`, descriptor fields and schema, JSON size,
  existing real paths, and write permissions. Use an unused output filename.
- Verification mismatch: do not edit the digest. Recover the original report/descriptor/sidecar,
  or repeat the documented audit and create a new association.
- Incomplete coverage or unexpected findings: inspect the audit configuration, scope, supported
  formats, split/annotation paths and limits. Do not substitute a successful association for evidence.
- Preserve acquisition/edition details, authorization, checksum of the original authorized copy if
  independently available, actual command/configuration, application version and report/sidecar
  together. VisionAudit does not compute a whole-dataset provenance checksum or verify upstream
  licensing. The report evidence and selector linkage do not prove the dataset is unmodified.

Integration tests use locally generated synthetic images/labels, with a clearly synthetic descriptor
rather than pretending to audit the public listed dataset. No actual catalog dataset's quality is
asserted by the tests. This local association does not require the OpenDatasets website, SDK,
network, API server, or extra runtime dependency once the descriptor has been saved.
