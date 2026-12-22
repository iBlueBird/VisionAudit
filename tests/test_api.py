"""API tests use synthetic directories and no external network."""

import threading
import time

import pytest
from PIL import Image

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from visionaudit import api

TOKEN = "test-local-token-only-0123456789"
AUTH = {"Authorization": "Bearer " + TOKEN}
BASE = "/api/v1/audits"


@pytest.fixture
def dataset(tmp_path):
    root = tmp_path / "datasets"
    root.mkdir()
    child = root / "child"
    child.mkdir()
    for i in range(3):
        Image.new("RGB", (20, 20)).save(child / f"{i}.png")
    return root


@pytest.fixture
def client(dataset):
    with TestClient(api.create_app(dataset, TOKEN), base_url="http://localhost:8000") as c:
        yield c


def ready(client, audit_id):
    for _ in range(200):
        response = client.get(f"{BASE}/{audit_id}", headers=AUTH)
        assert response.status_code == 200
        if response.json()["state"] in ("completed", "failed"):
            return response.json()
        time.sleep(0.01)
    pytest.fail("job did not finish")


def submit(client, **fields):
    return client.post(BASE, headers=AUTH, json={"dataset_path": "child", **fields})


def test_successful_job_and_pagination(client):
    r = submit(client, config={"quality": {}})
    assert r.status_code == 202
    assert r.json()["state"] == "queued"
    job = r.json()["audit_id"]
    status = ready(client, job)
    assert status["state"] == "completed"
    assert status["observed_files"] == 3
    assert status["stage"] == "finalizing"
    r = client.get(f"{BASE}/{job}/results", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["report"]["result"]["summary"]["readable"] == 3
    assert r.json()["report"]["coverage"]["quality"] == "complete"
    url = f"{BASE}/{job}/findings"
    page = client.get(url, headers=AUTH, params={"limit": 2}).json()
    assert len(page["rows"]) == 2 and page["next_offset"] == 2
    page = client.get(url, headers=AUTH, params={"limit": 2, "offset": 2}).json()
    assert len(page["rows"]) == 1 and page["next_offset"] is None
    assert client.get(url, headers=AUTH, params={"limit": 101}).status_code == 422
    assert client.get(url, headers=AUTH, params={"offset": -1}).status_code == 422


def test_auth_hosts_origins(client):
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/capabilities").status_code == 401
    assert client.get("/api/v1/capabilities", headers=AUTH).status_code == 200
    assert client.post(BASE, json={"dataset_path": "child"}).status_code == 401
    assert client.get(BASE + "/fake", headers=AUTH).status_code == 404
    assert client.get("/health", headers={"Host": "evil.invalid"}).status_code == 400
    assert client.get("/health", headers={"Origin": "https://evil.invalid"}).status_code == 403
    assert client.get("/health", headers={"Origin": "http://localhost:8000"}).status_code == 200
    assert client.get("/openapi.json").status_code == 200
    assert TOKEN not in client.get("/openapi.json").text


@pytest.mark.parametrize("path", ["../", "/etc", "child/../../", "C:/test", "child\\..", "nope"])
def test_path_rejections(client, path):
    assert submit(client, dataset_path=path).status_code == 422


def test_symlink_rejected(client, dataset, tmp_path):
    (dataset / "outside").symlink_to(tmp_path, target_is_directory=True)
    (dataset / "inside").symlink_to(dataset / "child", target_is_directory=True)
    for path in ("outside", "inside"):
        assert submit(client, dataset_path=path).status_code == 422


@pytest.mark.parametrize(
    "config",
    [
        {"max_pixels": 26_000_000},
        {"max_file_bytes": 100_000_000},
        {"duplicates": {"max_matches": 100_001}},
        {"duplicates": {"max_comparisons": 2_000_001}},
        {"annotations": {"format": "yolo", "max_annotation_bytes": 20_000_000}},
        {"quality": {"blur_threshold": -1}},
        {"unknown": True},
    ],
)
def test_resource_validation(client, config):
    assert submit(client, config=config).status_code == 422


def test_body_size(client):
    r = client.post(BASE, headers=AUTH, content=b"x" * (api.MAX_REQUEST_BYTES + 1))
    assert r.status_code == 413


def test_failure_and_errors_sanitized(client, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("/private/secret/location")

    monkeypatch.setattr(api, "run_audit", fail)
    job = submit(client).json()["audit_id"]
    result = ready(client, job)
    assert result["state"] == "failed" and result["error"] == "audit_failed"
    assert "private" not in str(result)
    assert client.get(f"{BASE}/{job}/results", headers=AUTH).status_code == 409


def test_result_limit(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_RESULT_BYTES", 1)
    job = submit(client).json()["audit_id"]
    assert ready(client, job)["error"] == "result_limit"


def test_retention_and_queue(dataset, monkeypatch):
    real_run = api.run_audit
    started = threading.Event()
    release = threading.Event()

    def wait_job(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(api, "run_audit", wait_job)
    with TestClient(
        api.create_app(dataset, TOKEN, capacity=2), base_url="http://localhost:8000"
    ) as c:
        try:
            first = submit(c).json()["audit_id"]
            assert started.wait(2)
            assert c.get(f"{BASE}/{first}", headers=AUTH).json()["state"] == "running"
            second = submit(c).json()["audit_id"]
            assert c.get(f"{BASE}/{second}", headers=AUTH).json()["state"] == "queued"
            assert submit(c).status_code == 429
        finally:
            release.set()
        assert ready(c, first)["state"] == "completed"
        assert ready(c, second)["state"] == "completed"
        assert submit(c).status_code == 202
        assert c.get(f"{BASE}/{first}", headers=AUTH).status_code == 404


def test_restart_clears_jobs(dataset):
    with TestClient(api.create_app(dataset, TOKEN), base_url="http://localhost:8000") as c:
        job = submit(c).json()["audit_id"]
        ready(c, job)
    with TestClient(api.create_app(dataset, TOKEN), base_url="http://localhost:8000") as c:
        assert c.get(f"{BASE}/{job}", headers=AUTH).status_code == 404


def test_bounded_results(client, monkeypatch):
    monkeypatch.setattr(api, "MAX_RESPONSE_BYTES", 1500)
    job = submit(client, config={"quality": {}}).json()["audit_id"]
    assert ready(client, job)["state"] == "completed"
    result = client.get(f"{BASE}/{job}/results", headers=AUTH)
    assert result.status_code == 200
    assert result.json()["report_omitted"] is True
    assert result.json()["report"] is None
    page = client.get(f"{BASE}/{job}/findings", headers=AUTH, params={"limit": 1})
    assert page.status_code == 200
    assert len(page.json()["rows"]) == 1


@pytest.mark.parametrize("suffix", ["", "/results", "/findings"])
def test_auth_on_every_job_endpoint(client, suffix):
    job = submit(client).json()["audit_id"]
    ready(client, job)
    url = f"{BASE}/{job}{suffix}"
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic abc"}):
        r = client.get(url, headers=headers)
        assert r.status_code == 401
        assert job not in r.text
    assert client.get(url, headers=AUTH).status_code == 200


def test_exact_host_and_duplicate_headers(client):
    for host in ("localhost:9999", "localhost", "127.0.0.1:80", "localhost:8000.invalid"):
        assert client.get("/health", headers={"Host": host}).status_code == 400
    assert (
        client.get("/health", headers=[("host", "localhost:8000"), ("host", "evil")]).status_code
        == 400
    )
    assert (
        client.get(
            "/health",
            headers=[("origin", "https://evil.invalid"), ("origin", "http://localhost:8000")],
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/capabilities",
            headers=[("authorization", "Bearer " + TOKEN), ("authorization", "Bearer wrong")],
        ).status_code
        == 400
    )
    assert "access-control-allow-origin" not in client.get("/health").headers
    assert client.get("/api/v1/capabilities", headers=AUTH).headers["cache-control"] == "no-store"


def test_request_validation_redacts_data(client):
    r = client.post(BASE, headers=AUTH, json={"dataset_path": "child", "unknown": "/secret/path"})
    assert r.status_code == 422
    assert "/secret/path" not in r.text
    assert r.headers["cache-control"] == "no-store"


def test_body_stream_bounds_timeout_and_declared_size(monkeypatch):
    import asyncio

    async def run(messages, headers=(), slow=False):
        responses = []

        async def inner(*args):
            pytest.fail("invalid request reached application")

        async def receive():
            if slow:
                await asyncio.sleep(1)
            return messages.pop(0)

        async def send(message):
            responses.append(message)

        boundary = api.LocalBoundary(inner, origins=("http://localhost:8000",), port=8000)
        await boundary(
            {"type": "http", "method": "POST", "headers": [(b"host", b"localhost:8000"), *headers]},
            receive,
            send,
        )
        return responses[0]["status"]

    assert (
        asyncio.run(
            run(
                [
                    {"type": "http.request", "body": b"x" * 40000, "more_body": True},
                    {"type": "http.request", "body": b"x" * 40000},
                ]
            )
        )
        == 413
    )
    assert asyncio.run(run([], [(b"content-length", b"65537")])) == 413
    monkeypatch.setattr(api, "REQUEST_TIMEOUT_SECONDS", 0.001)
    assert asyncio.run(run([], slow=True)) == 408


def test_reusing_app_lifespan_has_fresh_registry(dataset):
    app = api.create_app(dataset, TOKEN)
    previous = None
    for _ in range(2):
        with TestClient(app, base_url="http://localhost:8000") as c:
            r = submit(c)
            assert r.status_code == 202
            if _:
                assert c.get(f"{BASE}/{previous}", headers=AUTH).status_code == 404
            previous = r.json()["audit_id"]
            assert ready(c, previous)["state"] == "completed"
        assert app.state.jobs is None


def test_queued_dataset_directory_mutation_fails(dataset, monkeypatch):
    real_run = api.run_audit
    started = threading.Event()
    release = threading.Event()
    (dataset / "queued").mkdir()
    called = []

    def held(root, *args, **kwargs):
        called.append(root.name)
        started.set()
        assert release.wait(5)
        return real_run(root, *args, **kwargs)

    monkeypatch.setattr(api, "run_audit", held)
    with TestClient(api.create_app(dataset, TOKEN), base_url="http://localhost:8000") as c:
        first = submit(c).json()["audit_id"]
        try:
            assert started.wait(2)
            second = submit(c, dataset_path="queued").json()["audit_id"]
            (dataset / "queued").rename(dataset / "original")
            (dataset / "queued").mkdir()
        finally:
            release.set()
        assert ready(c, first)["state"] == "completed"
        assert ready(c, second)["error"] == "audit_failed"
        assert called == ["child"]


def test_configured_root_replacement_rejected(client, dataset):
    dataset.rename(dataset.with_name("original"))
    dataset.mkdir()
    (dataset / "child").mkdir()
    assert submit(client).status_code == 422


def test_response_size_is_enforced_on_actual_wire_and_fallback(client, monkeypatch):
    job = submit(client).json()["audit_id"]
    ready(client, job)
    url = f"{BASE}/{job}/results"
    response = client.get(url, headers=AUTH)
    monkeypatch.setattr(api, "MAX_RESPONSE_BYTES", len(response.content))
    exact = client.get(url, headers=AUTH)
    assert exact.status_code == 200 and not exact.json()["report_omitted"]
    monkeypatch.setattr(api, "MAX_RESPONSE_BYTES", len(response.content) - 1)
    assert client.get(url, headers=AUTH).json()["report_omitted"]
    monkeypatch.setattr(api, "MAX_RESPONSE_BYTES", 1)
    assert client.get(url, headers=AUTH).status_code == 413
    assert client.get(f"{BASE}/{job}/findings", headers=AUTH).status_code == 413


def test_concurrent_jobs_preserve_warning_filters(dataset):
    import warnings

    # Load optional CV modules before comparing the process-wide warning policy.
    api.run_audit(dataset / "child", api.AuditConfig(quality={}))
    before = warnings.filters[:]
    with TestClient(
        api.create_app(dataset, TOKEN, workers=2), base_url="http://localhost:8000"
    ) as c:
        first = submit(c, config={"quality": {}}).json()["audit_id"]
        second = submit(c, config={"quality": {}}).json()["audit_id"]
        assert ready(c, first)["state"] == "completed"
        assert ready(c, second)["state"] == "completed"
    assert warnings.filters == before


def test_dashboard_filtered_views_and_configuration(client, dataset):
    demo = dataset / "child"
    (demo / "images" / "train").mkdir(parents=True)
    (demo / "labels" / "train").mkdir(parents=True)
    Image.new("RGB", (64, 32)).save(demo / "images" / "train" / "object.png")
    (demo / "labels" / "train" / "object.txt").write_text("0 .5 .5 .2 .2\n")
    (demo / "classes.txt").write_text("person\n")
    config = {"annotations": {"format": "yolo", "class_file": "classes.txt"}, "statistics": {}}
    job = submit(client, config=config).json()["audit_id"]
    assert ready(client, job)["state"] == "completed"
    url = f"{BASE}/{job}/findings"
    result = client.get(f"{BASE}/{job}/results", headers=AUTH).json()
    assert result["config"]["annotations"]["format"] == "yolo"
    for table in ("annotation_images", "resolutions", "split_classes"):
        response = client.get(url, headers=AUTH, params={"table": table})
        assert response.status_code == 200 and response.json()["rows"]
    response = client.get(
        url,
        headers=AUTH,
        params={
            "table": "images",
            "q": "OBJECT",
            "filter_column": "status",
            "filter_value": "readable",
            "limit": 1,
        },
    )
    assert response.json()["next_offset"] is None
    assert response.json()["rows"][0][0] == "images/train/object.png"
    assert (
        client.get(
            url,
            headers=AUTH,
            params={"table": "images", "filter_column": "unknown", "filter_value": "readable"},
        ).status_code
        == 422
    )
    assert client.get(url, headers=AUTH, params={"q": "x" * 201}).status_code == 422
