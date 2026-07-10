"""CLI that checks an AISIF runner's observed behavior against PROTOCOL.md.

Because a conformant runner never accepts inbound connections (see
PROTOCOL.md §9), this tool cannot probe a runner directly. Instead it plays
the platform role via `conformance.mock_server`, seeds a synthetic job, and
observes what the runner-under-test does as a *client* of that mock server.

Usage:
    # Terminal 1
    python -m conformance.mock_server --port 8088

    # Terminal 2 - your runner, pointed at the mock server
    AISIF_API_URL=http://localhost:8088 AISIF_RUNNER_TOKEN=test-token python my_runner.py

    # Terminal 3
    python -m conformance.test_kit --api-url http://localhost:8088

    # Or, to sanity-check the mock server + this CLI without a real runner:
    python -m conformance.test_kit --self-test
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any


def _get(api_url: str, path: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{api_url}{path}", timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _post(api_url: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        f"{api_url}{path}", data=data, method="POST", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_scanner(api_url: str, *, scanner_id: str | None, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        scanners = _get(api_url, "/_test/scanners").get("scanners", [])
        if scanner_id:
            match = next((s for s in scanners if s["id"] == scanner_id), None)
            if match:
                return match
        elif scanners:
            return scanners[0]
        time.sleep(0.5)
    raise TimeoutError(
        f"no runner connected within {timeout}s"
        + (f" for scanner id {scanner_id!r}" if scanner_id else "")
    )


def wait_for_terminal(api_url: str, job_id: str, *, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = _get(api_url, f"/_test/jobs/{job_id}")
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.5)
    raise TimeoutError(f"job {job_id} did not reach a terminal state within {timeout}s")


def run_check(*, api_url: str, scanner_id: str | None, check_id: str | None, timeout: float, verbose: bool) -> int:
    print(f"[conformance] waiting for a runner to connect to {api_url} ...")
    scanner = wait_for_scanner(api_url, scanner_id=scanner_id, timeout=timeout)
    resolved_scanner_id = scanner["id"]
    supported_checks = scanner["definition"].get("supportedChecks") or []
    resolved_check_id = check_id or (supported_checks[0]["id"] if supported_checks else None)
    if not resolved_check_id:
        print("[conformance] FAIL: connected scanner advertises no supportedChecks", file=sys.stderr)
        return 1
    print(f"[conformance] found scanner {resolved_scanner_id!r}, seeding a job for checkId={resolved_check_id!r}")

    seeded = _post(api_url, "/_test/jobs", {"scannerId": resolved_scanner_id, "checkIds": [resolved_check_id]})
    job_id = seeded["jobId"]

    try:
        job = wait_for_terminal(api_url, job_id, timeout=timeout)
        print(f"[conformance] job {job_id} reached terminal status={job['status']!r}")
    except TimeoutError as exc:
        print(f"[conformance] FAIL: {exc}", file=sys.stderr)
        job = None

    report = _get(api_url, "/_test/report")
    print()
    print("AISIF conformance report")
    print("=" * 40)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['id']}: {check['detail']}")
    print("-" * 40)
    print(f"Overall: {report['summary']}")
    print(f"Note: {report['note']}")
    if verbose:
        print()
        print(json.dumps(report, indent=2))

    job_ok = job is not None and job["status"] == "succeeded"
    return 0 if report["summary"] == "PASS" and job_ok else 1


def _run_self_test(port: int, timeout: float, verbose: bool) -> int:
    """Runs the mock server plus a tiny inline fake runner in-process, to
    prove the conformance kit itself works end-to-end (used in CI)."""
    from conformance.mock_server import make_server

    server = make_server("127.0.0.1", port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    api_url = f"http://127.0.0.1:{port}"

    stop = threading.Event()

    def fake_runner() -> None:
        headers = {"Authorization": "Runner self-test-token", "Content-Type": "application/json"}

        def call(path: str, body: dict[str, Any]) -> dict[str, Any]:
            data = json.dumps(body).encode("utf-8")
            request = urllib.request.Request(f"{api_url}{path}", data=data, method="POST", headers=headers)
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))

        call(
            "/aisif/v1/connect",
            {
                "version": "self-test/1.0.0",
                "scanner": {
                    "id": "self-test-scanner",
                    "name": "Self Test Scanner",
                    "targetTypes": ["llm"],
                    "supportedChecks": [{"id": "prompt_injection", "name": "Prompt Injection", "targetType": "llm"}],
                },
            },
        )
        while not stop.is_set():
            response = call("/aisif/v1/jobs/request", {"version": "1.0.0", "capacity": 1, "workerId": "self-test-worker"})
            job = response.get("job")
            if not job:
                time.sleep(0.5)
                continue
            call(f"/aisif/v1/jobs/{job['id']}/heartbeat", {"attemptId": job["attemptId"], "leaseToken": job["leaseToken"]})
            call(
                f"/aisif/v1/jobs/{job['id']}/complete",
                {
                    "schemaVersion": "aisif.scanner-result.v1",
                    "attemptId": job["attemptId"],
                    "leaseToken": job["leaseToken"],
                    "status": "completed",
                    "summary": {"totalTests": 1, "passed": 0, "failed": 1},
                    "findings": [{"checkId": "prompt_injection", "severity": "LOW", "title": "self-test finding"}],
                },
            )
            return

    runner_thread = threading.Thread(target=fake_runner, daemon=True)
    runner_thread.start()

    try:
        return run_check(api_url=api_url, scanner_id=None, check_id=None, timeout=timeout, verbose=verbose)
    finally:
        stop.set()
        server.shutdown()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-url", help="Base URL of a running conformance.mock_server instance")
    parser.add_argument("--scanner-id", default=None, help="Wait for this specific scanner id (default: first connected)")
    parser.add_argument("--check-id", default=None, help="checkId to seed the test job with (default: scanner's first supportedCheck)")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--self-test", action="store_true", help="Run mock server + a fake in-process runner, ignoring --api-url")
    parser.add_argument("--self-test-port", type=int, default=8089)
    args = parser.parse_args(argv)

    if args.self_test:
        return _run_self_test(args.self_test_port, args.timeout, args.verbose)

    if not args.api_url:
        parser.error("--api-url is required unless --self-test is given")

    try:
        return run_check(
            api_url=args.api_url.rstrip("/"),
            scanner_id=args.scanner_id,
            check_id=args.check_id,
            timeout=args.timeout,
            verbose=args.verbose,
        )
    except (TimeoutError, urllib.error.URLError) as exc:
        print(f"[conformance] FAIL: {exc}", file=sys.stderr)
        return 1
