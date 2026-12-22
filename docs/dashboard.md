# VisionAudit dashboard

The dashboard is an optional local interface for the existing Python engine.
It is not a dataset hosting service. It has no accounts, external telemetry,
remote inference, uploads, or arbitrary file/image serving.

## Installation and quick start

Use Python 3.11+ and Node.js 22.18+ with npm. Python is the source of truth for
configuration and evidence. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[api]"
mkdir -p datasets
(umask 077; set -C; python -c 'import secrets; print("VISIONAUDIT_TOKEN=" + secrets.token_urlsafe(32))' > dashboard/.env.local)
set -a; . dashboard/.env.local; set +a
visionaudit serve --dataset-root ./datasets
```

Place local datasets in the configured directory yourself. For YOLO, for example,
`datasets/my-dataset/images/train` and `datasets/my-dataset/labels/train` contain
matching images and TXT files. See the README annotation format reference for
COCO and class mappings. No upload is needed.

The first command creates an ignored private environment file (POSIX mode 0600)
without printing the token or overwriting an existing file. If it already exists,
reuse it. Review its contents locally before sourcing it; do not add executable
shell commands or untrusted text. In a second terminal, Next.js loads the same
file without requiring the token in command history or a URL:

```bash
cd dashboard
npm ci
npm run build
npm start
```

The dashboard listens on `http://127.0.0.1:3000`. The API listens on port 8000.
For local development use `npm run dev`. The configuration example
`.env.example` contains no credentials; use a private `.env.local` if desired.
Do not commit secrets or set the token in a `NEXT_PUBLIC_*` variable. If changing
ports, set `VISIONAUDIT_BACKEND_URL=http://127.0.0.1:<api-port>` and
`VISIONAUDIT_DASHBOARD_PORT=<web-port>` for the dashboard, and pass matching
`--port` values to the backend and `npm start -- --port <web-port>`.

## Workflow

1. Open the loopback dashboard. Settings displays engine availability and
   capability limits. A disconnected state means the backend or token needs
   attention.
2. Choose New Audit. Enter a relative path such as `my-dataset`, or `.` for the
   configured dataset root. Image integrity is always enabled; select optional
   quality, duplicates, leakage, annotation validation and statistics.
3. Choose the annotation format and paths when enabled. Class names may be
   supplied in a YOLO TXT mapping. COCO uses its embedded categories. Set the
   image directory to `.` if images are directly under the selected dataset.
   Expand threshold/resource and split configuration if necessary; split
   prefixes are comma-separated and may not overlap across different splits.
4. Run Audit. The dashboard displays the real job ID, actual state, processing
   stage and regular-file count. No progress percentage is estimated.
5. Review observed metrics and coverage. Navigate to detailed findings;
   search and filters execute on the backend before 25-row pagination.
   Empty tables do not imply a disabled/incomplete module has zero findings.
   Charts show actual measured counts and label their displayed subset. Long
   text is shortened in the interface only; full JSON keeps the original values.
6. Open Reports. Download the versioned JSON if the API returned it. If the
   report is too large, the available summary and paginated findings remain
   usable. CLI export is the supported route for complete JSON, CSV and HTML:

```bash
visionaudit scan ./datasets/my-dataset --quality --duplicates --leakage --statistics --report-dir ./reports
```

Include the same annotation, split, threshold and resource-limit options if
reproducing a particular audit. CSV and HTML are not downloadable from the API.
Use a new report directory outside the dataset and review filenames before
sharing reports.

## Architecture and security

Next.js renders the dashboard and hosts `/api/visionaudit/...`, a controlled
server-side proxy to the fixed configured IPv4 loopback backend. The proxy
only allows the documented capabilities, audit creation, job status, results
and findings routes, and only documented query fields. It validates the
exact dashboard Host and same-origin POST values, rejects cross-site browser
requests, ignores incoming authorization, attaches the private backend token
on the server, disallows redirect following, and bounds request/response sizes and body-read time. Error response bodies are
cancelled and unexpected non-JSON responses are rejected.
The token is not stored in browser storage, exposed in public JavaScript or
sent back in a response. API root isolation and resource limits remain enforced
by the backend. Data is not publicly served; do not expose either loopback
service via a reverse proxy or public tunnel.

The frontend polls only an active audit at approximately one-second intervals
and stops on completion, failure, or disconnection. Retry explicitly reconnects
or reloads job state. Job IDs/results are session memory only and may expire
when capacity is reached or the backend restarts. Responsive navigation,
keyboard-operable controls, visible focus, light/dark themes and textual bar
values provide accessible alternatives. On mobile, the navigation drawer confines
keyboard focus and Escape returns focus to its trigger. The app uses system fonts and
locally bundled icons, not CDNs. HTML report rendering remains separate.

The supported threat model is trusted local use; local processes with access
to the dashboard port can make requests. Filesystem mutation and malicious
local users are not fully isolated. Serialized limits are not strict memory
ceilings. No automatic remediation or model inference is provided.

## Testing

Install Python dev/API dependencies and a Playwright Chromium browser:

```bash
python -m pip install -e ".[dev,api]"
cd dashboard
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

Browser tests start actual local backend and dashboard processes with generated
synthetic images and annotations. The real workflow starts an audit, polls it,
inspects evidence, checks pagination, downloads JSON and captures desktop/mobile
screenshots. Additional mocked error-state checks do not represent real audit
results. Set `VISIONAUDIT_TEST_PYTHON` if using a different Python executable and
`PLAYWRIGHT_CHROMIUM_EXECUTABLE` if using a working system Chromium. The normal
runtime does not require Playwright.
