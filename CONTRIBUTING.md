# Contributing to VisionAudit

VisionAudit is an independent BlueBird project under the MIT License. We welcome
reproducible bug reports, clarifications and focused pull requests. Start with
[the community guide](docs/community.md) or open a public issue for non-security
bugs and suggestions. Follow [SECURITY.md](SECURITY.md) for vulnerabilities.

1. Explain the expected behavior, observed evidence and user benefit. Discuss
   architecture changes, new formats, API/schema changes and dependencies before
   implementation.
2. Fork (or use a branch if you have write access), make a focused change, and
   add regression tests using generated synthetic images and labels.
3. From the repository root, use Python 3.11 or newer and an isolated environment:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e ".[dev,api]"
   ruff check .
   ruff format --check .
   python -m pytest
   python examples/synthetic_audit.py
   python -m build
   ```

   For dashboard changes, install Node 22.18+; in a second terminal with the Python
   environment active, run:

   ```bash
   cd dashboard
   npm ci
   npm run lint
   npm run typecheck
   npm test
   npm run build
   npx playwright install chromium
   npm run test:e2e
   ```

   Playwright may require OS packages; see its installation instructions
   ([Playwright browsers](https://playwright.dev/docs/browsers)).
4. Keep typed results, deterministic evidence, explicit incomplete coverage,
   stable CLI arguments and documented report contracts. Explain any compatibility
   impact rather than silently changing semantics.
5. Submit a PR describing the problem, fix, scope, actual test results and
   limitations. Maintainers review changes; CI success alone is not merge approval.

Never include real private dataset files, sensitive filenames, raw audit reports,
tokens, environment files or credentials in public artifacts. Do not upload
datasets to demonstrate a bug. The API/dashboard is intended for local use;
a public hosting change is outside the supported security model.
