"""HTTP client and durable outbox for the AISIF runner protocol.

Standard-library only by design (see CONTRIBUTING.md) — this keeps the SDK
trivially installable inside minimal tool containers that already have a
Python interpreter and nothing else.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import Finding, ResultSummary, ScannerDefinition, validate_finding

API_PREFIX = "/aisif/v1"


class AisifAPIError(RuntimeError):
    """Raised for any non-2xx response from the platform."""

    def __init__(self, method: str, url: str, status: int, body: str) -> None:
        super().__init__(f"{method} {url} failed with HTTP {status}: {body[:1000]}")
        self.method = method
        self.url = url
        self.status = status
        self.body = body


class RunnerOutbox:
    """Durable local queue for terminal (complete/fail) calls.

    Persists a pending call to disk *before* attempting delivery, so a
    runner process killed between "tool finished" and "result delivered"
    does not silently lose a result — see PROTOCOL.md §6. Using this is
    optional; a runner may call RunnerClient.complete()/fail() directly
    instead.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.pending_dir = self.root / "outbox" / "pending"
        self.rejected_dir = self.root / "outbox" / "rejected"
        self.pending_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.rejected_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, env_var: str = "AISIF_RUNNER_STATE_DIR", default: str = "/runner-state") -> "RunnerOutbox":
        import os

        return cls(os.environ.get(env_var, default))

    def enqueue(self, *, worker_id: str, kind: str, job: dict[str, Any], path: str, body: dict[str, Any]) -> Path:
        attempt_id = str(job.get("attemptId") or body.get("attemptId") or "")
        job_id = str(job.get("id") or "")
        envelope = {
            "kind": kind,
            "job": job,
            "path": path,
            "body": body,
            "workerId": worker_id,
            "createdAt": _utc_timestamp(),
            "lastError": None,
        }
        target = self.pending_dir / _outbox_filename(worker_id, job_id, attempt_id, kind)
        self._atomic_write_json(target, envelope)
        return target

    def flush(self, client: "RunnerClient", *, worker_id: str | None = None) -> bool:
        ok = True
        with self._lock:
            for path in self._pending_files(worker_id):
                try:
                    envelope = json.loads(path.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    continue
                except (OSError, json.JSONDecodeError) as exc:
                    self._reject_file(path, {"path": str(path)}, f"invalid outbox file: {exc}")
                    continue

                try:
                    client.post(str(envelope["path"]), dict(envelope["body"]))
                    path.unlink(missing_ok=True)
                    print(f"[aisif-sdk] delivered pending result {path.name}", flush=True)
                except AisifAPIError as exc:
                    if exc.status in {404, 409}:
                        self._reject_file(path, envelope, str(exc))
                        print(f"[aisif-sdk] rejected pending result {path.name}: {exc}", file=sys.stderr, flush=True)
                        continue
                    self._mark_pending_error(path, envelope, str(exc))
                    print(f"[aisif-sdk] pending result delivery failed: {exc}", file=sys.stderr, flush=True)
                    ok = False
                except Exception as exc:  # noqa: BLE001 - network/transient failures keep the result pending
                    self._mark_pending_error(path, envelope, str(exc))
                    print(f"[aisif-sdk] pending result delivery failed: {exc}", file=sys.stderr, flush=True)
                    ok = False
        return ok

    def has_pending_for_worker(self, worker_id: str) -> bool:
        return any(self._pending_files(worker_id))

    def has_pending_attempt(self, *, worker_id: str, attempt_id: str | None) -> bool:
        if not attempt_id:
            return False
        for path in self._pending_files(worker_id):
            try:
                envelope = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            job = envelope.get("job") if isinstance(envelope, dict) else {}
            body = envelope.get("body") if isinstance(envelope, dict) else {}
            if str((job or {}).get("attemptId") or (body or {}).get("attemptId") or "") == str(attempt_id):
                return True
        return False

    def _pending_files(self, worker_id: str | None = None) -> list[Path]:
        paths = sorted(self.pending_dir.glob("*.json"))
        if worker_id is None:
            return paths
        prefix = _safe_file_part(worker_id) + "-"
        return [path for path in paths if path.name.startswith(prefix)]

    def _mark_pending_error(self, path: Path, envelope: dict[str, Any], error: str) -> None:
        envelope["lastError"] = error
        envelope["lastErrorAt"] = _utc_timestamp()
        try:
            self._atomic_write_json(path, envelope)
        except OSError as exc:
            print(f"[aisif-sdk] failed to update pending outbox file {path}: {exc}", file=sys.stderr, flush=True)

    def _reject_file(self, path: Path, envelope: dict[str, Any], error: str) -> None:
        envelope["lastError"] = error
        envelope["rejectedAt"] = _utc_timestamp()
        target = self.rejected_dir / path.name
        try:
            self._atomic_write_json(target, envelope)
            path.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[aisif-sdk] failed to move outbox file to rejected {path}: {exc}", file=sys.stderr, flush=True)

    def _atomic_write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".tmp-{threading.get_ident()}")
        tmp.write_text(json.dumps(payload, sort_keys=True, indent=2), encoding="utf-8")
        tmp.replace(path)


class RunnerClient:
    """Thin HTTP client for the AISIF runner protocol (see spec/openapi.yaml)."""

    def __init__(
        self,
        api_url: str,
        token: str,
        *,
        timeout_seconds: int = 30,
        outbox: RunnerOutbox | None = None,
        worker_id: str = "default",
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.outbox = outbox
        self.worker_id = _normalize_worker_id(worker_id)

    def connect(self, *, version: str, scanner: ScannerDefinition) -> dict[str, Any]:
        return self.post(f"{API_PREFIX}/connect", {"version": version, "scanner": scanner})

    def request_job(self, *, version: str, capacity: int = 1, worker_id: str | None = None) -> dict[str, Any]:
        return self.post(
            f"{API_PREFIX}/jobs/request",
            {"version": version, "capacity": capacity, "workerId": worker_id or self.worker_id},
        )

    def heartbeat(self, job: dict[str, Any]) -> dict[str, Any]:
        return self.post(
            f"{API_PREFIX}/jobs/{job['id']}/heartbeat",
            {"attemptId": job["attemptId"], "leaseToken": job["leaseToken"]},
        )

    def log(self, job: dict[str, Any], message: str, *, level: str = "info", event_type: str = "log") -> None:
        self.post(
            f"{API_PREFIX}/jobs/{job['id']}/logs",
            {
                "attemptId": job["attemptId"],
                "leaseToken": job["leaseToken"],
                "events": [{"type": event_type, "level": level, "message": message}],
            },
        )

    def complete(
        self,
        job: dict[str, Any],
        *,
        summary: ResultSummary,
        findings: list[Finding],
        native: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        allowed_check_ids = {str(item) for item in (job.get("scan", {}).get("checkIds") or [])}
        for finding in findings:
            validate_finding(dict(finding), allowed_check_ids=allowed_check_ids)

        path = f"{API_PREFIX}/jobs/{job['id']}/complete"
        body = {
            "schemaVersion": "aisif.scanner-result.v1",
            "attemptId": job["attemptId"],
            "leaseToken": job["leaseToken"],
            "status": "completed",
            "summary": summary,
            "findings": findings,
            "artifactIds": [],
            "native": native or {},
        }
        if self.outbox is None:
            return self.post(path, body)
        self.outbox.enqueue(worker_id=self.worker_id, kind="complete", job=job, path=path, body=body)
        delivered = self.outbox.flush(self, worker_id=self.worker_id)
        return {"ok": delivered}

    def fail(self, job: dict[str, Any], message: str, *, error_type: str = "runner_error", exit_code: int | None = None) -> None:
        path = f"{API_PREFIX}/jobs/{job['id']}/fail"
        body = {
            "attemptId": job["attemptId"],
            "leaseToken": job["leaseToken"],
            "errorType": error_type,
            "errorMessage": message[:4000],
            "exitCode": exit_code,
            "artifactIds": [],
        }
        if self.outbox is None:
            self.post(path, body)
            return
        self.outbox.enqueue(worker_id=self.worker_id, kind="fail", job=job, path=path, body=body)
        self.outbox.flush(self, worker_id=self.worker_id)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", path, payload)

    def request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.api_url}{path}"
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Runner {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise AisifAPIError(method, url, exc.code, body) from exc
        if not raw:
            return {}
        return json.loads(raw)


def _normalize_worker_id(value: str | None) -> str:
    item = str(value or "default").strip()
    if not item:
        return "default"
    return item[:128]


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _outbox_filename(worker_id: str, job_id: str, attempt_id: str, kind: str) -> str:
    parts = [_safe_file_part(worker_id), _safe_file_part(job_id), _safe_file_part(attempt_id), _safe_file_part(kind)]
    return "-".join(parts) + ".json"


def _safe_file_part(value: str) -> str:
    safe = []
    for char in str(value or "unknown"):
        if char.isalnum() or char in {"_", ".", "-"}:
            safe.append(char)
        else:
            safe.append("_")
    result = "".join(safe).strip("._-")
    return (result or "unknown")[:160]
