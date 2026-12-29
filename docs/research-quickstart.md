# Reproduce a local audit

Install from a reviewed source checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
visionaudit --version
python examples/synthetic_audit.py
```

The example creates two identical 80×80 synthetic images in distinct splits,
with one valid YOLO box per image. It invokes the installed CLI and tests the
expected aggregate counts: two readable images, one exact duplicate group,
one cross-split leakage finding and two valid annotation records. It uses a
new temporary directory, cleans it up, and sends nothing over the network.

The intentional duplication is evidence of overlap only in this synthetic
fixture. No public dataset is assessed. Do not infer real-world model performance,
annotation accuracy or absence of other leakage. See the
[optional OpenDatasets workflow](opendatasets-integration.md) for authorized local
copies and report association.

## Citing the tool

Use [CITATION.cff](../CITATION.cff) for project attribution. Include the exact
source commit (`git rev-parse HEAD`), the CLI-reported version, access date,
effective audit configuration, and report SHA-256. A candidate version number
alone does not identify an immutable source revision. No release DOI is claimed.
If a future approved archival release has a DOI, cite that archive as well.

Cite original dataset publications, providers, editions and licenses separately.
BlueBird does not own upstream datasets. Preserve authorized acquisition details
and record known coverage limitations without sharing sensitive local files.
