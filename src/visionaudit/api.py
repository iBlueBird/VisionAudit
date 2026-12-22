"""Authenticated local-only API with a bounded in-memory job registry."""

import asyncio
import hmac
import os
import stat
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib.metadata import version
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator

from visionaudit.audit import AuditConfig, AuditReport, run_audit
from visionaudit.extended_models import ExtendedScanResult
from visionaudit.reports import TABLES, rows, summary
from visionaudit.scanner import DEFAULT_MAX_FILE_BYTES, DEFAULT_MAX_PIXELS

MAX_RESULT_BYTES = 16 * 1024 * 1024
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 64 * 1024
REQUEST_TIMEOUT_SECONDS = 30
State = Literal["queued", "running", "completed", "failed"]
Table = Literal[
    "coverage",
    "images",
    "discovery_issues",
    "duplicates",
    "leakage",
    "annotation_issues",
    "classes",
    "annotation_images",
    "resolutions",
    "split_classes",
]

FINDINGS_TABLES = {
    **TABLES,
    "annotation_images": (
        "path",
        "annotation_path",
        "status",
        "valid_objects",
        "invalid_records",
        "skipped_records",
    ),
    "resolutions": ("resolution", "images"),
    "split_classes": (
        "split",
        "class_id",
        "object_count",
        "image_count",
        "proportion",
        "difference_from_overall",
    ),
}


def finding_rows(report: AuditReport, table: Table):
    """Dashboard-only additional paginated views; keep CSV contract unchanged."""
    if table in TABLES:
        yield from rows(report, table)
        return
    result = report.result
    if not isinstance(result, ExtendedScanResult):
        return
    if table == "annotation_images" and result.annotations:
        for row in result.annotations.images:
            yield (
                row.relative_path,
                row.annotation_path,
                row.status,
                None if row.status in ("missing", "uninspected") else len(row.objects),
                row.invalid_records,
                row.skipped_records,
            )
    if table == "resolutions" and result.statistics:
        yield from sorted(result.statistics.resolution_distribution.items())
    if table == "split_classes" and result.statistics:
        for split in result.statistics.splits:
            for row in split.class_distribution or ():
                yield (
                    split.split,
                    row.class_id,
                    row.object_count,
                    row.image_count,
                    row.proportion,
                    row.difference_from_overall,
                )


class AuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_path: Annotated[str, Field(min_length=1, max_length=1024)]
    config: AuditConfig = Field(default_factory=AuditConfig)

    @model_validator(mode="after")
    def resource_limits(self):
        c = self.config
        if c.max_pixels > DEFAULT_MAX_PIXELS or c.max_file_bytes > DEFAULT_MAX_FILE_BYTES:
            raise ValueError("API image limits cannot exceed scanner defaults")
        if c.duplicates and (
            c.duplicates.max_comparisons > 2_000_000 or c.duplicates.max_matches > 100_000
        ):
            raise ValueError("API duplicate limits cannot exceed scanner defaults")
        if c.annotations and c.annotations.max_annotation_bytes > 16 * 1024 * 1024:
            raise ValueError("API annotation limit cannot exceed scanner default")
        return self


class JobStatus(BaseModel):
    audit_id: str
    state: State
    stage: str | None = None
    observed_files: int = 0
    error: Literal["audit_failed", "result_limit"] | None = None


class FindingsPage(BaseModel):
    table: Table
    columns: tuple[str, ...]
    offset: int
    next_offset: int | None
    rows: list[tuple]


class ResultsResponse(BaseModel):
    summary: dict
    report: AuditReport | None = None
    report_omitted: bool = False
    config: AuditConfig | None = None


@dataclass
class Job:
    id: str
    state: State = "queued"
    stage: str | None = None
    observed_files: int = 0
    error: Literal["audit_failed", "result_limit"] | None = None
    report: AuditReport | None = None


def directory_identity(path: Path) -> tuple[int, int]:
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError("dataset must be a real directory")
    return info.st_dev, info.st_ino


def safe_dataset(root: Path, name: str) -> Path:
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or ".." in path.parts
        or "\\" in name
        or ":" in name
        or any(ord(c) < 32 for c in name)
    ):
        raise ValueError("dataset path must be relative to the allowed root")
    directory_identity(root)
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("dataset symlinks are not allowed")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_dir():
        raise ValueError("dataset must be an accessible directory within allowed root")
    return resolved


class Jobs:
    def __init__(self, root: Path, workers: int, capacity: int):
        self.root = root
        self.root_identity = directory_identity(root)
        self.closed = False
        self.capacity = capacity
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=workers)

    def dataset(self, name: str) -> tuple[Path, tuple[int, int]]:
        if directory_identity(self.root) != self.root_identity:
            raise ValueError("configured dataset root changed; restart server")
        root = safe_dataset(self.root, name)
        return root, directory_identity(root)

    def submit(self, request: AuditRequest) -> JobStatus:
        _, identity = self.dataset(request.dataset_path)
        with self.lock:
            if self.closed:
                raise HTTPException(503, "Audit service unavailable.")
            oldest = None
            if len(self.jobs) >= self.capacity:
                oldest = next(
                    (k for k, j in self.jobs.items() if j.state in ("completed", "failed")), None
                )
                if oldest is None:
                    raise HTTPException(429, "Audit capacity reached; retry when a job finishes.")
            job = Job(uuid.uuid4().hex)
            try:
                # The worker must acquire this lock before marking running.
                self.executor.submit(self.execute, job, request, identity)
            except RuntimeError:
                raise HTTPException(503, "Audit service unavailable.") from None
            if oldest is not None:
                del self.jobs[oldest]
            self.jobs[job.id] = job
            return JobStatus(audit_id=job.id, state="queued")

    def execute(self, job: Job, request: AuditRequest, identity: tuple[int, int]):
        with self.lock:
            job.state = "running"
        try:
            root, actual = self.dataset(request.dataset_path)
            if actual != identity:
                raise ValueError("dataset directory changed before audit")

            def progress(stage: str, observed_files: int):
                with self.lock:
                    job.stage, job.observed_files = stage, observed_files

            report = run_audit(root, request.config, progress=progress)
            if self.dataset(request.dataset_path) != (root, identity):
                raise ValueError("dataset directory changed during audit")
            if len(report.model_dump_json().encode("utf-8")) > MAX_RESULT_BYTES:
                with self.lock:
                    job.state, job.error = "failed", "result_limit"
                return
        except Exception:
            # Never return internal exception text or local filesystem information.
            with self.lock:
                job.state, job.error = "failed", "audit_failed"
            return
        with self.lock:
            job.report, job.state = report, "completed"

    def close(self):
        with self.lock:
            self.closed = True
        self.executor.shutdown(wait=True, cancel_futures=True)
        with self.lock:
            self.jobs.clear()

    def status(self, audit_id: str) -> JobStatus:
        with self.lock:
            j = self.jobs.get(audit_id)
            if j is None:
                raise HTTPException(404, "Audit not found.")
            return JobStatus(
                audit_id=j.id,
                state=j.state,
                error=j.error,
                stage=j.stage,
                observed_files=j.observed_files,
            )

    def result(self, audit_id: str) -> AuditReport:
        with self.lock:
            j = self.jobs.get(audit_id)
            if j is None:
                raise HTTPException(404, "Audit not found.")
            if j.report is None:
                raise HTTPException(409, "Audit results are not available.")
            return j.report


class LocalBoundary:
    """Reject untrusted origins and bound request bodies before JSON parsing."""

    def __init__(self, app, origins: tuple[str, ...], port: int):
        self.app = app
        self.origins = set(origins)
        self.hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
        if port == 80:
            self.hosts.update(("localhost", "127.0.0.1"))
            self.origins.update(("http://localhost", "http://127.0.0.1"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def no_cache(message):
            if message["type"] == "http.response.start":
                message = dict(message)
                message["headers"] = [*message["headers"], (b"cache-control", b"no-store")]
            await send(message)

        def header_values(name):
            return [value.decode("latin-1") for key, value in scope["headers"] if key == name]

        async def reject(code, detail):
            await JSONResponse({"detail": detail}, status_code=code)(scope, receive, no_cache)

        hosts = header_values(b"host")
        if len(hosts) != 1 or hosts[0].lower() not in self.hosts:
            await reject(400, "Host not allowed.")
            return
        origins = header_values(b"origin")
        if len(origins) > 1 or (origins and origins[0] not in self.origins):
            await reject(403, "Origin not allowed.")
            return
        if len(header_values(b"authorization")) > 1:
            await reject(400, "Ambiguous authorization header.")
            return
        if scope["method"] == "POST":
            lengths = header_values(b"content-length")
            if lengths:
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    await reject(400, "Invalid request length.")
                    return
                # Avoid converting unbounded decimal strings to integers.
                if len(lengths[0]) > 10 or int(lengths[0]) > MAX_REQUEST_BYTES:
                    await reject(413, "Request too large.")
                    return
            # Bound both buffered bytes and time spent awaiting a slow POST.
            body = bytearray()
            try:
                async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                            await reject(413, "Request too large.")
                            return
                        body.extend(chunk)
                        if not message.get("more_body", False):
                            break
            except TimeoutError:
                await reject(408, "Request body timeout.")
                return
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": bytes(body), "more_body": False}
                return await receive()

            await self.app(scope, replay, no_cache)
        else:
            await self.app(scope, receive, no_cache)


def create_app(
    dataset_root: Path | str, token: str, *, port: int = 8000, workers: int = 1, capacity: int = 4
) -> FastAPI:
    if (
        not 24 <= len(token) <= 256
        or not token.isascii()
        or any(not 33 <= ord(c) <= 126 for c in token)
    ):
        raise ValueError("configure a private printable ASCII token of 24–256 characters")
    if not 1 <= port <= 65535:
        raise ValueError("API port must be between 1 and 65535")
    if not 1 <= workers <= 2 or not workers <= capacity <= 8:
        raise ValueError("workers must be 1–2 and retention capacity at most 8")
    raw = Path(dataset_root).expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    root = Path(os.path.abspath(raw))
    if any(p.is_symlink() for p in (raw, *raw.parents, root, *root.parents)) or not root.is_dir():
        raise ValueError("allowed dataset root must be an accessible non-symlink directory")
    root_identity = directory_identity(root)
    if root.resolve(strict=True) != root or directory_identity(root) != root_identity:
        raise ValueError("allowed dataset root changed during configuration")

    @asynccontextmanager
    async def lifespan(app):
        if directory_identity(root) != root_identity:
            raise ValueError("configured dataset root changed")
        jobs = Jobs(root, workers, capacity)
        app.state.jobs = jobs
        try:
            yield
        finally:
            jobs.close()
            app.state.jobs = None

    app = FastAPI(
        title="VisionAudit local API",
        version="1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.add_middleware(
        LocalBoundary, origins=(f"http://127.0.0.1:{port}", f"http://localhost:{port}"), port=port
    )
    bearer = HTTPBearer(auto_error=False)

    def authorize(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if credentials is None or not hmac.compare_digest(
            credentials.credentials.encode("utf-8"), token.encode("ascii")
        ):
            raise HTTPException(
                401, "Valid local bearer token required.", headers={"WWW-Authenticate": "Bearer"}
            )

    auth = [Depends(authorize)]

    def registry() -> Jobs:
        jobs = getattr(app.state, "jobs", None)
        if jobs is None:
            raise HTTPException(503, "Audit service unavailable.")
        return jobs

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError):
        return JSONResponse({"detail": "Invalid request or audit configuration."}, status_code=422)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/v1/capabilities", dependencies=auth)
    def capabilities():
        return {
            "schema_version": "1.0",
            "modules": [
                "integrity",
                "quality",
                "duplicates",
                "leakage",
                "annotations",
                "statistics",
            ],
            "workers": workers,
            "retention_capacity": capacity,
            "max_result_bytes": MAX_RESULT_BYTES,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "max_page_rows": 100,
            "findings_tables": list(FINDINGS_TABLES),
            "visionaudit_version": version("visionaudit"),
        }

    @app.post("/api/v1/audits", response_model=JobStatus, status_code=202, dependencies=auth)
    def create(request: AuditRequest):
        try:
            return registry().submit(request)
        except (OSError, ValueError, RuntimeError):
            raise HTTPException(422, "Invalid or inaccessible dataset path.") from None

    @app.get("/api/v1/audits/{audit_id}", response_model=JobStatus, dependencies=auth)
    def status(audit_id: str):
        return registry().status(audit_id)

    @app.get("/api/v1/audits/{audit_id}/results", response_model=ResultsResponse, dependencies=auth)
    def results(audit_id: str):
        report = registry().result(audit_id)
        response = ResultsResponse(summary=summary(report), report=report, config=report.config)
        body = response.model_dump_json().encode("utf-8")
        if len(body) > MAX_RESPONSE_BYTES:
            body = (
                ResultsResponse(summary=summary(report), report_omitted=True, config=report.config)
                .model_dump_json()
                .encode("utf-8")
            )
        if len(body) > MAX_RESPONSE_BYTES:
            raise HTTPException(413, "Summary exceeds response limit; use findings or CLI.")
        return Response(body, media_type="application/json")

    @app.get("/api/v1/audits/{audit_id}/findings", response_model=FindingsPage, dependencies=auth)
    def findings(
        audit_id: str,
        table: Table = "images",
        offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        q: Annotated[str, Query(max_length=200)] = "",
        filter_column: Annotated[str | None, Query(max_length=64)] = None,
        filter_value: Annotated[str | None, Query(max_length=200)] = None,
    ):
        report = registry().result(audit_id)
        columns = FINDINGS_TABLES[table]
        if (filter_column is None) != (filter_value is None) or (
            filter_column is not None and filter_column not in columns
        ):
            raise HTTPException(422, "Invalid findings filter.")
        column_index = columns.index(filter_column) if filter_column is not None else None

        def matches(row):
            if column_index is not None and str(row[column_index]) != filter_value:
                return False
            return not q or any(q.casefold() in str(value).casefold() for value in row)

        filtered = (row for row in finding_rows(report, table) if matches(row))
        page = list(islice(filtered, offset, offset + limit + 1))
        response = FindingsPage(
            table=table,
            columns=columns,
            offset=offset,
            next_offset=offset + limit if len(page) > limit else None,
            rows=page[:limit],
        )
        body = response.model_dump_json().encode("utf-8")
        if len(body) > MAX_RESPONSE_BYTES:
            raise HTTPException(413, "Page exceeds response limit; request fewer rows.")
        return Response(body, media_type="application/json")

    return app
