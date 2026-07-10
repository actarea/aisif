import json
from unittest.mock import patch

import pytest

from aisif_sdk import AisifAPIError, FindingValidationError, RunnerClient


class _FakeHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_request_sends_runner_auth_header_and_json_body():
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.headers)
        captured["data"] = json.loads(request.data)
        return _FakeHTTPResponse(json.dumps({"ok": True}).encode("utf-8"))

    client = RunnerClient("https://platform.example", "sekret-token")
    with patch("aisif_sdk.client.urllib.request.urlopen", fake_urlopen):
        result = client.post("/aisif/v1/connect", {"version": "1.0.0"})

    assert result == {"ok": True}
    assert captured["url"] == "https://platform.example/aisif/v1/connect"
    # urllib normalizes header casing to Title-Case
    assert captured["headers"]["Authorization"] == "Runner sekret-token"
    assert captured["data"] == {"version": "1.0.0"}


def test_request_raises_aisif_api_error_on_http_error():
    import urllib.error

    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, None
        )

    client = RunnerClient("https://platform.example", "bad-token")
    with patch("aisif_sdk.client.urllib.request.urlopen", fake_urlopen):
        with pytest.raises(AisifAPIError) as exc_info:
            client.post("/aisif/v1/connect", {})

    assert exc_info.value.status == 401


def test_complete_validates_findings_before_sending():
    client = RunnerClient("https://platform.example", "token")
    job = {
        "id": "job1",
        "attemptId": "att1",
        "leaseToken": "lt1",
        "scan": {"checkIds": ["prompt_injection"]},
    }

    with patch("aisif_sdk.client.urllib.request.urlopen") as mock_urlopen:
        with pytest.raises(FindingValidationError):
            client.complete(
                job,
                summary={"totalTests": 1, "passed": 0, "failed": 1},
                findings=[{"checkId": "not_requested", "title": "x"}],
            )
    # No HTTP call should have been attempted for an invalid payload.
    mock_urlopen.assert_not_called()


def test_complete_sends_valid_findings():
    captured = {}

    def fake_urlopen(request, timeout):
        captured["data"] = json.loads(request.data)
        return _FakeHTTPResponse(json.dumps({"ok": True}).encode("utf-8"))

    client = RunnerClient("https://platform.example", "token")
    job = {
        "id": "job1",
        "attemptId": "att1",
        "leaseToken": "lt1",
        "scan": {"checkIds": ["prompt_injection"]},
    }

    with patch("aisif_sdk.client.urllib.request.urlopen", fake_urlopen):
        client.complete(
            job,
            summary={"totalTests": 1, "passed": 1, "failed": 0},
            findings=[{"checkId": "prompt_injection", "title": "ok"}],
        )

    assert captured["data"]["schemaVersion"] == "aisif.scanner-result.v1"
    assert captured["data"]["findings"][0]["checkId"] == "prompt_injection"
