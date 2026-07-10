import json
import threading
import time
import urllib.request

import pytest

from conformance.mock_server import make_server


@pytest.fixture()
def server():
    srv = make_server("127.0.0.1", 0)  # port 0 = let the OS pick a free port
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()


def _post(api_url, path, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Runner {token}"
    request = urllib.request.Request(
        f"{api_url}{path}", data=json.dumps(body).encode("utf-8"), method="POST", headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get(api_url, path):
    with urllib.request.urlopen(f"{api_url}{path}", timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def test_connect_requires_auth(server):
    status, body = _post(server, "/aisif/v1/connect", {"scanner": {"id": "tool"}})
    assert status == 401


def test_connect_rejects_second_owner_of_same_scanner_id(server):
    scanner = {"id": "tool", "name": "Tool", "targetTypes": ["llm"], "supportedChecks": [{"id": "prompt_injection"}]}
    status, _ = _post(server, "/aisif/v1/connect", {"version": "1.0", "scanner": scanner}, token="token-a")
    assert status == 200
    status, body = _post(server, "/aisif/v1/connect", {"version": "1.0", "scanner": scanner}, token="token-b")
    assert status == 409


def test_full_job_lifecycle(server):
    scanner = {"id": "tool", "name": "Tool", "targetTypes": ["llm"], "supportedChecks": [{"id": "prompt_injection"}]}
    status, _ = _post(server, "/aisif/v1/connect", {"version": "1.0", "scanner": scanner}, token="tok")
    assert status == 200

    status, seeded = _post(server, "/_test/jobs", {"scannerId": "tool", "checkIds": ["prompt_injection"]})
    assert status == 200
    job_id = seeded["jobId"]

    status, response = _post(
        server, "/aisif/v1/jobs/request", {"version": "1.0", "capacity": 1, "workerId": "w1"}, token="tok"
    )
    assert status == 200
    assert response["reason"] == "idle"
    job = response["job"]
    assert job["id"] == job_id

    status, hb = _post(
        server,
        f"/aisif/v1/jobs/{job_id}/heartbeat",
        {"attemptId": job["attemptId"], "leaseToken": job["leaseToken"]},
        token="tok",
    )
    assert status == 200
    assert hb["cancelRequested"] is False

    body = {
        "schemaVersion": "aisif.scanner-result.v1",
        "attemptId": job["attemptId"],
        "leaseToken": job["leaseToken"],
        "status": "completed",
        "summary": {"totalTests": 1, "passed": 1, "failed": 0},
        "findings": [],
    }
    status, result = _post(server, f"/aisif/v1/jobs/{job_id}/complete", body, token="tok")
    assert status == 200
    assert result["ok"] is True

    # Idempotent retry with the identical body must succeed silently.
    status, result = _post(server, f"/aisif/v1/jobs/{job_id}/complete", body, token="tok")
    assert status == 200

    # A different terminal body for the same attempt is a genuine conflict.
    conflicting = dict(body, summary={"totalTests": 2, "passed": 2, "failed": 0})
    status, result = _post(server, f"/aisif/v1/jobs/{job_id}/complete", conflicting, token="tok")
    assert status == 409

    status, job_state = _get(server, f"/_test/jobs/{job_id}")
    assert job_state["status"] == "succeeded"


def test_complete_rejects_finding_with_foreign_check_id(server):
    scanner = {"id": "tool", "name": "Tool", "targetTypes": ["llm"], "supportedChecks": [{"id": "prompt_injection"}]}
    _post(server, "/aisif/v1/connect", {"version": "1.0", "scanner": scanner}, token="tok")
    _, seeded = _post(server, "/_test/jobs", {"scannerId": "tool", "checkIds": ["prompt_injection"]})
    job_id = seeded["jobId"]
    _, response = _post(server, "/aisif/v1/jobs/request", {"version": "1.0", "capacity": 1, "workerId": "w1"}, token="tok")
    job = response["job"]

    body = {
        "schemaVersion": "aisif.scanner-result.v1",
        "attemptId": job["attemptId"],
        "leaseToken": job["leaseToken"],
        "status": "completed",
        "summary": {},
        "findings": [{"checkId": "not_requested"}],
    }
    status, result = _post(server, f"/aisif/v1/jobs/{job_id}/complete", body, token="tok")
    assert status == 400


def test_worker_busy_when_polling_again_before_terminal(server):
    scanner = {"id": "tool", "name": "Tool", "targetTypes": ["llm"], "supportedChecks": [{"id": "prompt_injection"}]}
    _post(server, "/aisif/v1/connect", {"version": "1.0", "scanner": scanner}, token="tok")
    _post(server, "/_test/jobs", {"scannerId": "tool", "checkIds": ["prompt_injection"]})

    _, first = _post(server, "/aisif/v1/jobs/request", {"version": "1.0", "capacity": 1, "workerId": "w1"}, token="tok")
    assert first["reason"] == "idle"

    _, second = _post(server, "/aisif/v1/jobs/request", {"version": "1.0", "capacity": 1, "workerId": "w1"}, token="tok")
    assert second["reason"] == "worker_busy"
    assert second["activeJob"]["id"] == first["job"]["id"]
