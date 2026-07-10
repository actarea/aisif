"""The Runner Runtime Algorithm (see PROTOCOL.md) implemented in Python.

Any language can implement this same loop against spec/openapi.yaml; this
module is the reference, not the only valid implementation.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Callable

from .client import AisifAPIError, RunnerClient, RunnerOutbox
from .models import Job, ScannerDefinition

MAX_CAPTURE_BYTES = 50 * 1024 * 1024


class Heartbeat(AbstractContextManager["Heartbeat"]):
    """Background thread that keeps a job's lease alive while it runs.

    Usage::

        with Heartbeat(client, job) as hb:
            run_the_tool()
            if hb.cancel_requested:
                ...
    """

    def __init__(self, client: RunnerClient, job: dict[str, Any]) -> None:
        self.client = client
        self.job = job
        self.cancel_requested = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _loop(self) -> None:
        interval = max(5, int(self.job.get("heartbeatIntervalSeconds") or 30))
        while not self._stop.wait(interval):
            try:
                response = self.client.heartbeat(self.job)
                self.cancel_requested = bool(response.get("cancelRequested"))
            except Exception as exc:  # noqa: BLE001 - a heartbeat failure must not kill the tool process
                print(f"[aisif-sdk] heartbeat failed: {exc}", file=sys.stderr, flush=True)


def run_forever(
    *,
    scanner: ScannerDefinition,
    handle_job: Callable[[RunnerClient, Job], None],
    version: str = "1.0.0",
) -> None:
    """Entry point for a runner process. Blocks forever.

    Reads AISIF_API_URL / AISIF_RUNNER_TOKEN(_FILE) / AISIF_RUNNER_WORKERS /
    AISIF_RUNNER_CAPACITY / AISIF_RUNNER_STATE_DIR from the environment.
    """
    api_url = os.environ.get("AISIF_API_URL", "http://localhost:8000")
    token = _runner_token()
    worker_count = _int_env("AISIF_RUNNER_WORKERS", 1, minimum=1)
    capacity = _int_env("AISIF_RUNNER_CAPACITY", worker_count, minimum=1)
    outbox = RunnerOutbox.from_env()
    coordinator = RunnerClient(api_url, token, outbox=outbox)
    _connect_forever(coordinator, scanner=scanner, version=version)
    outbox.flush(coordinator)

    scanner_id = str(scanner.get("id") or "scanner")
    hostname = socket.gethostname() or "host"
    print(f"[aisif-sdk] starting {worker_count} worker(s), capacity={capacity}", flush=True)
    threads = []
    for index in range(worker_count):
        worker_id = _normalize_worker_id(f"{scanner_id}-{hostname}-{index + 1}")
        client = RunnerClient(api_url, token, outbox=outbox, worker_id=worker_id)
        thread = threading.Thread(
            target=_worker_loop,
            name=f"aisif-runner-{index + 1}",
            args=(client, worker_id, version, capacity, handle_job),
            daemon=False,
        )
        thread.start()
        threads.append(thread)

    for thread in threads:
        thread.join()


def _worker_loop(
    client: RunnerClient,
    worker_id: str,
    version: str,
    capacity: int,
    handle_job: Callable[[RunnerClient, Job], None],
) -> None:
    print(f"[aisif-sdk] worker started id={worker_id}", flush=True)
    while True:
        try:
            if client.outbox is not None and not client.outbox.flush(client, worker_id=worker_id):
                time.sleep(10)
                continue

            response = client.request_job(version=version, capacity=capacity, worker_id=worker_id)
            job = response.get("job")
            if not job:
                _handle_empty_job_response(client, worker_id, response)
                continue

            print(f"[aisif-sdk] worker {worker_id} leased job={job.get('id')} attempt={job.get('attemptId')}", flush=True)
            try:
                handle_job(client, job)
            except Exception as exc:  # noqa: BLE001 - convert tool/runner exceptions into terminal failures
                print(f"[aisif-sdk] worker {worker_id} job failed before terminal result: {exc}", file=sys.stderr, flush=True)
                traceback.print_exc()
                try:
                    client.fail(job, traceback.format_exc(), error_type="runner_exception")
                except Exception as fail_exc:  # noqa: BLE001
                    print(f"[aisif-sdk] failed to enqueue runner exception result: {fail_exc}", file=sys.stderr, flush=True)

            if client.outbox is not None:
                client.outbox.flush(client, worker_id=worker_id)
        except AisifAPIError as exc:
            if exc.status == 401:
                print(
                    "[aisif-sdk] unauthorized runner token; check AISIF_RUNNER_TOKEN(_FILE) and "
                    "that this runner has not been paused/revoked by the platform operator",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(60)
                continue
            print(f"[aisif-sdk] worker {worker_id} API error: {exc}", file=sys.stderr, flush=True)
            time.sleep(10)
        except Exception as exc:  # noqa: BLE001 - runner daemon keeps polling after transient failures
            print(f"[aisif-sdk] worker {worker_id} loop error: {exc}", file=sys.stderr, flush=True)
            traceback.print_exc()
            time.sleep(10)


def _handle_empty_job_response(client: RunnerClient, worker_id: str, response: dict[str, Any]) -> None:
    reason = str(response.get("reason") or "no_job")
    retry_after = int(response.get("retryAfterSeconds") or 15)
    active_job = response.get("activeJob") if isinstance(response.get("activeJob"), dict) else None
    if reason == "worker_busy" and active_job:
        attempt_id = str(active_job.get("attemptId") or "")
        if client.outbox is not None and client.outbox.has_pending_attempt(worker_id=worker_id, attempt_id=attempt_id):
            print(f"[aisif-sdk] worker {worker_id} has pending result for active attempt={attempt_id}", flush=True)
            client.outbox.flush(client, worker_id=worker_id)
        else:
            print(
                f"[aisif-sdk] worker {worker_id} is still busy with job={active_job.get('id')} "
                f"attempt={attempt_id}; waiting for lease/requeue",
                flush=True,
            )
    time.sleep(retry_after)


def run_invocation(payload: dict[str, Any], *, timeout_seconds: int) -> dict[str, Any]:
    """Run a native tool as a subprocess in a scratch workspace.

    payload: {"command": [...], "files": {name: content}, "env": {...},
              "output_files": [names to read back], "timeout": seconds}
    Returns: {"status", "exit_code", "stdout", "stderr", "files", "duration", "error"}
    """
    command = payload.get("command")
    if not isinstance(command, list) or not command:
        return {"status": "failed", "error": "command is required", "exit_code": 1}

    files = payload.get("files") if isinstance(payload.get("files"), dict) else {}
    output_files = payload.get("output_files") if isinstance(payload.get("output_files"), list) else []
    child_env = os.environ.copy()
    if isinstance(payload.get("env"), dict):
        child_env.update({str(key): str(value) for key, value in payload["env"].items()})

    timeout = int(payload.get("timeout") or timeout_seconds)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="aisif-runner-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        for name, content in files.items():
            file_path = _safe_workspace_path(tmp_path, str(name))
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(str(content), encoding="utf-8")

        print(f"[aisif-sdk] starting command: {_format_command(command)}", flush=True)
        print(f"[aisif-sdk] working directory: {tmp_dir}", flush=True)
        try:
            process = subprocess.Popen(
                [str(part) for part in command],
                cwd=tmp_dir,
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            stdout_chunks: list[str] = []
            stderr_chunks: list[str] = []
            stdout_thread = threading.Thread(
                target=_capture_process_stream,
                args=(process.stdout, "stdout", stdout_chunks),
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=_capture_process_stream,
                args=(process.stderr, "stderr", stderr_chunks),
                daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()
            timed_out = False
            try:
                exit_code = int(process.wait(timeout=timeout if timeout > 0 else None))
            except subprocess.TimeoutExpired:
                timed_out = True
                print("[aisif-sdk] command timeout reached; terminating process", file=sys.stderr, flush=True)
                process.terminate()
                try:
                    exit_code = int(process.wait(timeout=5))
                except subprocess.TimeoutExpired:
                    print("[aisif-sdk] process did not terminate; killing process", file=sys.stderr, flush=True)
                    process.kill()
                    exit_code = int(process.wait())
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            stdout = "".join(stdout_chunks)
            stderr = "".join(stderr_chunks)
            if timed_out:
                exit_code = 124
                error = "Command timed out"
            else:
                error = None if exit_code == 0 else f"Command exited with code {exit_code}"
        except subprocess.TimeoutExpired as exc:
            stdout = _decode_process_output(exc.stdout)
            stderr = _decode_process_output(exc.stderr)
            exit_code = 124
            error = "Command timed out"
        except OSError as exc:
            stdout = ""
            stderr = ""
            exit_code = 1
            error = str(exc)

        result_files: dict[str, str] = {}
        for name in output_files:
            try:
                result_files[str(name)] = _safe_workspace_path(tmp_path, str(name)).read_text(encoding="utf-8")
            except OSError:
                continue

    duration = time.monotonic() - start
    status = "completed" if exit_code == 0 and error is None else "failed"
    error_detail = None if status == "completed" else _process_error_detail(error, stderr, stdout)
    print(f"[aisif-sdk] finished status={status} exit={exit_code} duration={duration:.2f}s", flush=True)
    return {
        "status": status,
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "files": result_files,
        "duration": duration,
        "error": error_detail,
    }


def _safe_workspace_path(root: Path, name: str) -> Path:
    path = root.joinpath(name).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"path escapes runner workspace: {name}") from exc
    return path


def _decode_process_output(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _capture_process_stream(stream: Any, label: str, chunks: list[str]) -> None:
    if stream is None:
        return
    captured_bytes = 0
    try:
        for line in iter(stream.readline, ""):
            if not line:
                break
            print(f"[aisif-sdk:{label}] {line}", end="" if line.endswith("\n") else "\n", flush=True)
            encoded = line.encode("utf-8", errors="replace")
            if captured_bytes < MAX_CAPTURE_BYTES:
                remaining = MAX_CAPTURE_BYTES - captured_bytes
                if len(encoded) <= remaining:
                    chunks.append(line)
                    captured_bytes += len(encoded)
                else:
                    chunks.append(encoded[:remaining].decode("utf-8", errors="replace"))
                    captured_bytes = MAX_CAPTURE_BYTES
    finally:
        try:
            stream.close()
        except OSError:
            pass


def _process_error_detail(error: str | None, stderr: str, stdout: str) -> str:
    parts = [error or "Command failed"]
    stderr = stderr.strip()
    stdout = stdout.strip()
    if stderr:
        parts.append(f"stderr:\n{_tail(stderr)}")
    elif stdout:
        parts.append(f"stdout:\n{_tail(stdout)}")
    return "\n\n".join(parts)


def _tail(value: str, limit: int = 6000) -> str:
    if len(value) <= limit:
        return value
    return value[-limit:]


def _format_command(command: list[Any]) -> str:
    return " ".join(str(part) for part in command)


def normalize_summary(summary: dict[str, Any] | None) -> dict[str, int | float]:
    """Accepts either camelCase or snake_case summary keys from a native tool
    and normalizes them to the wire schema's camelCase form."""
    data = summary if isinstance(summary, dict) else {}
    total = _int_value(data, "totalTests", "total_tests", "total_cases")
    passed = _int_value(data, "passed", "passed_cases")
    failed = _int_value(data, "failed", "failed_cases")
    result: dict[str, int | float] = {"totalTests": total, "passed": passed, "failed": failed}
    duration = _float_value(data, "durationSeconds", "duration_seconds")
    if duration:
        result["durationSeconds"] = duration
    return result


def scanner_check(check_id: str, name: str, *, target_type: str = "llm", description: str = "") -> dict[str, Any]:
    return {"id": check_id, "name": name, "targetType": target_type, "description": description}


def first_check(job: dict[str, Any]) -> str:
    checks = job.get("scan", {}).get("checkIds") or []
    return str(checks[0]) if checks else "unknown"


def ensure_check_id(findings: list[dict[str, Any]], job: dict[str, Any], mapper: Callable[[dict[str, Any]], str | None]) -> list[dict[str, Any]]:
    """Attach/repair each finding's checkId using a tool-specific mapper,
    falling back to the job's first requested checkId if the mapper can't
    determine one or maps to something outside the requested set."""
    allowed = {str(item) for item in (job.get("scan", {}).get("checkIds") or [])}
    fallback = first_check(job)
    result: list[dict[str, Any]] = []
    for finding in findings:
        item = dict(finding)
        check_id = str(item.get("checkId") or item.get("check_id") or mapper(item) or fallback)
        if allowed and check_id not in allowed:
            check_id = fallback
        item["checkId"] = check_id
        result.append(item)
    return result


def _connect_forever(client: RunnerClient, *, scanner: dict[str, Any], version: str) -> None:
    while True:
        try:
            response = client.connect(version=version, scanner=scanner)
            print(f"[aisif-sdk] connected scanner={response.get('scannerId')}", flush=True)
            return
        except AisifAPIError as exc:
            if exc.status == 401:
                print(
                    "[aisif-sdk] unauthorized during connect; check AISIF_RUNNER_TOKEN(_FILE)/config",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(60)
                continue
            print(f"[aisif-sdk] connect API error: {exc}", file=sys.stderr, flush=True)
            time.sleep(5)
        except Exception as exc:  # noqa: BLE001 - platform may still be booting
            print(f"[aisif-sdk] connect failed: {exc}", file=sys.stderr, flush=True)
            time.sleep(5)


def _normalize_worker_id(value: str | None) -> str:
    item = str(value or "default").strip()
    if not item:
        return "default"
    return item[:128]


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, value)


def _runner_token() -> str:
    token = os.environ.get("AISIF_RUNNER_TOKEN", "").strip()
    if token:
        return token
    token_file = os.environ.get("AISIF_RUNNER_TOKEN_FILE", "").strip()
    if token_file:
        try:
            token = open(token_file, encoding="utf-8").read().strip()
        except FileNotFoundError as exc:
            raise SystemExit(f"AISIF_RUNNER_TOKEN_FILE does not exist: {token_file}") from exc
        if token:
            return token
    raise SystemExit("AISIF_RUNNER_TOKEN or AISIF_RUNNER_TOKEN_FILE is required")


def _int_value(data: dict[str, Any], *keys: str) -> int:
    for key in keys:
        value = data.get(key)
        if isinstance(value, (int, float)):
            return int(value)
    return 0


def _float_value(data: dict[str, Any], *keys: str) -> float:
    for key in keys:
        value = data.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0
