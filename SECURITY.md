# Security policy

## Support and boundaries

VisionAudit 1.0.0 is a source release candidate, not a published package or a
maintenance SLA. Security issues are triaged against the latest reviewed main
revision; fixes may not be backported. Use a trusted stable filesystem, inspect
unknown datasets cautiously, maintain patched dependencies, and keep reports local.
The tool is not a sandbox for hostile concurrent filesystem replacements or
clinical certification. API/dashboard service is loopback-only in the documented
setup; do not expose it to an untrusted network. Protect the bearer token.

## Report privately

If the repository's [Security page](https://github.com/iBlueBird/VisionAudit/security)
offers private vulnerability reporting, use it. If it is unavailable, open a
minimal [public issue](https://github.com/iBlueBird/VisionAudit/issues/new) requesting
a private reporting channel **without describing the vulnerability**. Repository
owners can then arrange a private channel. Do not include secrets, live exploitation
details, private filenames or actual sensitive images in any public report.

When a private reporting channel is available, include the affected commit,
environment/version, impact, minimal synthetic reproduction and remediation
suggestion if available. Redact personal data and tokens. Please coordinate
disclosure with maintainers to allow a reasonable remediation window. There is no
promised response time or bug bounty.

## Scanning

The current CI runs automated tests and builds. Dedicated code and advisory scanning
are proposed separately and must be reviewed independently. Automated checks aid
triage, but a successful workflow is not proof that no vulnerabilities exist.
