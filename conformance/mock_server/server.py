"""In-memory mock implementation of the AISIF platform side of the protocol.

This is deliberately NOT production-grade (no persistence, no real
concurrency limits, short default timings for fast test runs) — it exists
only so a runner author, in any language, can point their implementation at
something real and get pass/fail feedback via `conformance.test_kit`.

Endpoints implemented under /aisif/v1/* mirror spec/openapi.yaml. Endpoints
under /_test/* are conformance-kit-only test hooks, not part of the AISIF
protocol itself — a real platform has no equivalent of them.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 5
DEFAULT_LEASE_SECONDS = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


class ConformanceState:
    """All server state, guarded by a single lock (this is a test tool, not
    a performance-sensitive service)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.scanners: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []

    def record(self, event_type: str, **fields: Any) -> None:
        self.events.append({"ts": _iso(_now()), "type": event_type, **fields})

    def find_scanner_by_token(self, token: str) -> dict[str, Any] | None:
        for scanner in self.scanners.values():
            if scanner["token"] == token:
                return scanner
        return None


class ConformanceHandler(BaseHTTPRequestHandler):
    state: ConformanceState  # set by make_server()
    server_version = "aisif-conformance-mock/0.1"

    # -- plumbing -----------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        pass  # keep test output quiet; use --verbose flag in test_kit for visibility instead

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, detail: str) -> None:
        self._send_json(status, {"detail": detail})

    def _runner_token(self) -> str | None:
        header = self.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "runner" or not token:
            return None
        return token

    def _authenticated_scanner(self) -> dict[str, Any] | None:
        token = self._runner_token()
        if not token:
            return None
        return self.state.find_scanner_by_token(token)

    # -- routing --------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - stdlib method name
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        if self.path == "/_test/report":
            self._handle_report()
            return
        if self.path == "/_test/scanners":
            return self._handle_list_scanners()
        match = re.fullmatch(r"/_test/jobs/([^/]+)", self.path)
        if match:
            self._handle_get_job(match.group(1))
            return
        self._error(404, "not found")

    def do_POST(self) -> None:  # noqa: N802 - stdlib method name
        try:
            if self.path == "/aisif/v1/connect":
                return self._handle_connect()
            if self.path == "/aisif/v1/jobs/request":
                return self._handle_request_job()
            if self.path == "/_test/jobs":
                return self._handle_seed_job()
            if self.path == "/_test/reset":
                with self.state.lock:
                    self.state.reset()
                return self._send_json(200, {"ok": True})

            match = re.fullmatch(r"/aisif/v1/jobs/([^/]+)/(heartbeat|logs|artifacts|complete|fail)", self.path)
            if match:
                job_id, action = match.group(1), match.group(2)
                return self._handle_job_action(job_id, action)

            self._error(404, "not found")
        except json.JSONDecodeError:
            self._error(400, "malformed JSON body")

    # -- /aisif/v1/connect ------------------------------------------------

    def _handle_connect(self) -> None:
        token = self._runner_token()
        if not token:
            return self._error(401, "Runner token required")
        body = self._read_json()
        scanner = body.get("scanner") or {}
        scanner_id = str(scanner.get("id") or "")
        if not scanner_id:
            return self._error(400, "scanner.id is required")

        with self.state.lock:
            existing = self.state.scanners.get(scanner_id)
            if existing is not None and existing["token"] != token:
                return self._error(409, f"scanner id {scanner_id!r} is already registered by a different runner token")
            self.state.scanners[scanner_id] = {
                "id": scanner_id,
                "token": token,
                "definition": scanner,
                "version": body.get("version"),
                "connectedAt": _iso(_now()),
                "connectCount": (existing or {}).get("connectCount", 0) + 1,
            }
            self.state.record("connect", scannerId=scanner_id, version=body.get("version"), scanner=scanner)

        self._send_json(200, {"runnerId": f"run_{scanner_id}", "scannerId": scanner_id, "connected": True})

    # -- /aisif/v1/jobs/request ------------------------------------------

    def _handle_request_job(self) -> None:
        scanner = self._authenticated_scanner()
        if scanner is None:
            return self._error(401, "Invalid runner token")
        body = self._read_json()
        worker_id = str(body.get("workerId") or "default")

        with self.state.lock:
            self.state.record("requestJob", scannerId=scanner["id"], workerId=worker_id, capacity=body.get("capacity"))

            # worker_busy: this worker already owns a running attempt
            for job in self.state.jobs.values():
                attempt = job.get("attempt")
                if job["status"] == "running" and attempt and attempt["workerId"] == worker_id:
                    return self._send_json(200, {
                        "job": None,
                        "retryAfterSeconds": 2,
                        "reason": "worker_busy",
                        "activeJob": {
                            "id": job["id"], "runId": job["id"], "attemptId": attempt["attemptId"],
                            "scannerId": job["scannerId"], "status": job["status"],
                            "leaseExpiresAt": attempt["leaseExpiresAt"], "heartbeatAt": attempt.get("lastHeartbeatAt"),
                        },
                    })

            for job in self.state.jobs.values():
                if job["scannerId"] == scanner["id"] and job["status"] == "queued":
                    attempt_id = f"att_{uuid.uuid4().hex[:12]}"
                    lease_token = secrets.token_urlsafe(24)
                    lease_expires = _now() + timedelta(seconds=DEFAULT_LEASE_SECONDS)
                    job["status"] = "running"
                    job["attempt"] = {
                        "attemptId": attempt_id,
                        "leaseToken": lease_token,
                        "workerId": worker_id,
                        "leaseExpiresAt": _iso(lease_expires),
                        "heartbeats": [],
                        "startedAt": _iso(_now()),
                    }
                    self.state.record("jobLeased", jobId=job["id"], attemptId=attempt_id, workerId=worker_id)
                    return self._send_json(200, {
                        "job": {
                            "id": job["id"],
                            "runId": job["id"],
                            "attemptId": attempt_id,
                            "leaseToken": lease_token,
                            "workerId": worker_id,
                            "scanner": {"id": scanner["id"], "targetType": job.get("targetType", "llm")},
                            "target": job["target"],
                            "scan": {"checkIds": job["checkIds"], "options": job.get("options", {}), "targetType": job.get("targetType", "llm")},
                            "heartbeatIntervalSeconds": DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
                        },
                        "retryAfterSeconds": 2,
                        "reason": "idle",
                    })

            return self._send_json(200, {"job": None, "retryAfterSeconds": 2, "reason": "no_job"})

    # -- /aisif/v1/jobs/{id}/{action} ------------------------------------

    def _handle_job_action(self, job_id: str, action: str) -> None:
        scanner = self._authenticated_scanner()
        if scanner is None:
            return self._error(401, "Invalid runner token")

        if action == "artifacts":
            return self._handle_artifact_upload(job_id, scanner)

        body = self._read_json()
        with self.state.lock:
            job = self.state.jobs.get(job_id)
            if job is None:
                return self._error(404, "job not found")
            attempt = job.get("attempt")
            attempt_matches = (
                attempt is not None
                and attempt["attemptId"] == body.get("attemptId")
                and attempt["leaseToken"] == body.get("leaseToken")
            )
            if not attempt_matches:
                return self._error(409, "the job lease is no longer owned by this runner")
            # heartbeat/logs require the attempt to still be actively running;
            # complete/fail are intentionally allowed even if the job already
            # reached a terminal state, so that an idempotent retry (see
            # PROTOCOL.md §5) is evaluated by _handle_terminal's own
            # body-hash comparison instead of being rejected here first.
            if action in {"heartbeat", "logs"} and job["status"] != "running":
                return self._error(409, "the job lease is no longer owned by this runner")

            if action == "heartbeat":
                attempt["heartbeats"].append(_iso(_now()))
                attempt["leaseExpiresAt"] = _iso(_now() + timedelta(seconds=DEFAULT_LEASE_SECONDS))
                attempt["lastHeartbeatAt"] = _iso(_now())
                self.state.record("heartbeat", jobId=job_id, attemptId=attempt["attemptId"])
                return self._send_json(200, {"cancelRequested": False, "leaseExpiresAt": attempt["leaseExpiresAt"]})

            if action == "logs":
                self.state.record("logs", jobId=job_id, events=body.get("events", []))
                return self._send_json(200, {"ok": True})

            if action in {"complete", "fail"}:
                return self._handle_terminal(job, attempt, action, body)

        self._error(404, "unknown action")

    def _handle_terminal(self, job: dict[str, Any], attempt: dict[str, Any], action: str, body: dict[str, Any]) -> None:
        body_hash = hash(json.dumps(body, sort_keys=True))
        existing = job.get("result")
        if existing is not None:
            if existing["bodyHash"] == body_hash:
                return self._send_json(200, {"ok": True})  # idempotent replay
            return self._error(409, "a different terminal payload was already recorded for this attempt")

        if action == "complete":
            allowed = set(job["checkIds"])
            for finding in body.get("findings", []):
                check_id = str(finding.get("checkId") or finding.get("check_id") or "")
                if not check_id:
                    return self._error(400, "finding.checkId is required")
                if allowed and check_id not in allowed:
                    return self._error(400, f"finding.checkId {check_id!r} is not part of this job")
            job["status"] = "succeeded"
        else:
            if not body.get("errorMessage"):
                return self._error(400, "errorMessage is required")
            job["status"] = "failed"

        job["result"] = {"kind": action, "body": body, "bodyHash": body_hash, "at": _iso(_now())}
        self.state.record("terminal", jobId=job["id"], attemptId=attempt["attemptId"], kind=action)
        self._send_json(200, {"ok": True})

    def _handle_artifact_upload(self, job_id: str, scanner: dict[str, Any]) -> None:
        # Minimal multipart/form-data parsing (stdlib `cgi` module was
        # removed in Python 3.13, so this is hand-rolled and intentionally
        # only as robust as this test tool needs to be).
        content_type = self.headers.get("Content-Type", "")
        match = re.search(r'boundary="?([^";]+)"?', content_type)
        if not match:
            return self._error(400, "expected multipart/form-data with a boundary")
        boundary = ("--" + match.group(1)).encode("utf-8")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        parts = [part for part in raw.split(boundary) if part.strip(b"\r\n-")]

        fields: dict[str, str] = {}
        file_size = 0
        for part in parts:
            header_blob, _, content = part.partition(b"\r\n\r\n")
            content = content.rstrip(b"\r\n")
            name_match = re.search(rb'name="([^"]+)"', header_blob)
            if not name_match:
                continue
            field_name = name_match.group(1).decode("utf-8")
            if field_name == "file":
                file_size = len(content)
            else:
                fields[field_name] = content.decode("utf-8", errors="replace")

        with self.state.lock:
            job = self.state.jobs.get(job_id)
            if job is None:
                return self._error(404, "job not found")
            attempt = job.get("attempt")
            if attempt is None or attempt["attemptId"] != fields.get("attemptId") or attempt["leaseToken"] != fields.get("leaseToken"):
                return self._error(409, "the job lease is no longer owned by this runner")
            artifact_id = f"art_{uuid.uuid4().hex[:12]}"
            self.state.record("artifact", jobId=job_id, artifactId=artifact_id, kind=fields.get("kind"), sizeBytes=file_size)

        self._send_json(200, {"artifactId": artifact_id, "sha256": "unchecked-by-mock", "sizeBytes": file_size, "storageBackend": "memory"})

    # -- /_test/* ---------------------------------------------------------

    def _handle_seed_job(self) -> None:
        body = self._read_json()
        scanner_id = str(body.get("scannerId") or "")
        check_ids = body.get("checkIds") or []
        if not scanner_id or not check_ids:
            return self._error(400, "scannerId and checkIds are required")
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        with self.state.lock:
            self.state.jobs[job_id] = {
                "id": job_id,
                "scannerId": scanner_id,
                "status": "queued",
                "checkIds": check_ids,
                "target": body.get("target") or {"type": "llm", "endpoint": "https://example.invalid/v1/chat/completions"},
                "options": body.get("options") or {},
                "targetType": body.get("targetType", "llm"),
                "attempt": None,
                "result": None,
                "createdAt": _iso(_now()),
            }
            self.state.record("jobSeeded", jobId=job_id, scannerId=scanner_id, checkIds=check_ids)
        self._send_json(200, {"jobId": job_id})

    def _handle_get_job(self, job_id: str) -> None:
        with self.state.lock:
            job = self.state.jobs.get(job_id)
            if job is None:
                return self._error(404, "job not found")
            self._send_json(200, job)

    def _handle_report(self) -> None:
        with self.state.lock:
            report = build_report(self.state)
        self._send_json(200, report)

    def _handle_list_scanners(self) -> None:
        with self.state.lock:
            scanners = [
                {"id": scanner["id"], "definition": scanner["definition"], "connectCount": scanner["connectCount"]}
                for scanner in self.state.scanners.values()
            ]
        self._send_json(200, {"scanners": scanners})


def build_report(state: ConformanceState) -> dict[str, Any]:
    """Turn recorded events into a pass/fail checklist against PROTOCOL.md."""
    event_types = [event["type"] for event in state.events]
    checks: list[dict[str, Any]] = []

    def add(id_: str, passed: bool, detail: str) -> None:
        checks.append({"id": id_, "passed": passed, "detail": detail})

    connected = "connect" in event_types
    add("connect", connected, "Runner called POST /aisif/v1/connect" if connected else "No connect() observed yet")

    if connected:
        last_connect = next(e for e in reversed(state.events) if e["type"] == "connect")
        scanner = last_connect.get("scanner") or {}
        has_required_fields = all(scanner.get(field) for field in ("id", "name", "targetTypes", "supportedChecks"))
        add(
            "scanner-definition-shape",
            has_required_fields,
            "scanner definition includes id/name/targetTypes/supportedChecks" if has_required_fields
            else f"scanner definition missing required fields: {scanner}",
        )

    polled = "requestJob" in event_types
    add("poll-for-jobs", polled, "Runner called POST /aisif/v1/jobs/request" if polled else "No requestJob() observed yet")

    leased = "jobLeased" in event_types
    add("lease-job", leased, "A seeded job was leased by the runner" if leased else "No job has been leased yet")

    heartbeats = [e for e in state.events if e["type"] == "heartbeat"]
    add(
        "heartbeat",
        bool(heartbeats) or not leased,
        f"{len(heartbeats)} heartbeat(s) observed" if heartbeats else "No heartbeats observed (only relevant if the job ran longer than one heartbeat interval)",
    )

    terminal_events = [e for e in state.events if e["type"] == "terminal"]
    add(
        "terminal-result",
        bool(terminal_events) or not leased,
        f"Reached terminal state via {terminal_events[-1]['kind']}()" if terminal_events else "No complete()/fail() observed yet",
    )

    all_passed = all(check["passed"] for check in checks)
    return {
        "summary": "PASS" if all_passed else "INCOMPLETE",
        "checks": checks,
        "note": (
            "Idempotency of complete()/fail() retries and 'no inbound ports' are "
            "protocol properties this mock cannot fully verify automatically — see PROTOCOL.md."
        ),
        "eventCount": len(state.events),
    }


def make_server(host: str = "127.0.0.1", port: int = 8088) -> ThreadingHTTPServer:
    state = ConformanceState()

    class _BoundHandler(ConformanceHandler):
        pass

    _BoundHandler.state = state
    server = ThreadingHTTPServer((host, port), _BoundHandler)
    server.aisif_state = state  # type: ignore[attr-defined]
    return server
