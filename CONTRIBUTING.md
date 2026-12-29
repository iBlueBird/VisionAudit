# Contributing to VisionAudit

VisionAudit is an open-source BlueBird project licensed under MIT. Please open
an issue to discuss a reproducible bug, audit method or use case before major
changes. Use a branch and focused changes with clear tests; preserve typed
results, deterministic evidence and explicit incomplete analysis. Do not include
private datasets, filenames, report artifacts or tokens in issues or commits.

Backend: install `.[dev,api]`, run `pytest`, `ruff check .`,
`ruff format --check .`, and `python -m build`. Frontend: `cd dashboard`,
`npm ci`, `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`,
then `npm run test:e2e` with Playwright Chromium. Use synthetic images and
annotations for regression tests. Avoid public hosting of the local service.
