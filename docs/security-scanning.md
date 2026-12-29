# Security scanning coverage

At the Phase 9 merge (012b741), CI tested Python 3.11–3.14, CLI help/version,
wheel/sdist builds, Ruff, dashboard lint/TypeScript/unit tests, Next.js build
and real local Chromium scenarios. Only CI was version-controlled; no dedicated
CodeQL or dependency-advisory audit ran as a workflow. Ruff lint is not a
vulnerability scanner. Repository-level alert settings and private vulnerability
reporting were not verified.

This Phase 10 proposal adds CodeQL for Python and JavaScript/TypeScript using
GitHub's public-repository advanced setup, with read-only contents, upload-only
security-events permission, and pinned action commits. It runs on PRs targeting
main, pushes to main, a weekly schedule and authorized manual dispatch. It does
not introduce a service or a repository secret. See [GitHub CodeQL setup](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configuring-advanced-setup-for-code-scanning).

The existing CI adds Python package advisory checking for resolved installed
dependencies on Python 3.12 (dev + API included), excluding the unpublished
local VisionAudit distribution, and npm advisory checks against the dashboard
lockfile. No automatic dependency fixes or risk suppression. Audit only the
resolved environment, rather than claiming all possible unpinned Python
resolution paths or all platform wheels were evaluated. Alerts or advisory-feed
failures require explicit review, not an assumed pass.

Review the actual analysis jobs, code scanning findings and advisory outputs
before release. Native image codecs, operating system packages, dependency
supply-chain issues, unsafe concurrent filesystem changes and unknown future
vulnerabilities are not comprehensively covered. CodeQL and advisory databases
cannot establish security or raw data safety. Review action pins and dependency
findings monthly; update only with validation. Enable private reporting through
repository settings after owner review if not already available.

## Unresolved release blocker recorded 2026-12-29

The first strict Python advisory scan resolved Pillow 13.0.0 and reported
[GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
(moderate, CVSS 5.7). The official advisory lists affected versions through
13.0.0 and no patched release. Its triggering condition involves ImageMath
integer division or modulo on specially chosen mode-I pixel data. A text search
of VisionAudit's source, tests and dashboard found no direct ImageMath or
_imagingmath references. That is not a full proof of non-reachability or a reason
to suppress the advisory. Keep the strict check in place and this candidate
unmerged/unpublished; evaluate and retest the next verified patched upstream
release before a release decision. Do not switch to unreviewed forks or source
builds and do not silently downgrade to an affected version. No risk exception
has been approved.
