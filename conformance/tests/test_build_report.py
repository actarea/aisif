from conformance.mock_server.server import ConformanceState, build_report


def test_empty_state_reports_no_connect():
    state = ConformanceState()
    report = build_report(state)
    assert report["summary"] == "INCOMPLETE"
    connect_check = next(c for c in report["checks"] if c["id"] == "connect")
    assert connect_check["passed"] is False


def test_full_happy_path_reports_pass():
    state = ConformanceState()
    state.record(
        "connect",
        scannerId="tool",
        version="1.0",
        scanner={"id": "tool", "name": "Tool", "targetTypes": ["llm"], "supportedChecks": [{"id": "prompt_injection"}]},
    )
    state.record("requestJob", scannerId="tool", workerId="w1", capacity=1)
    state.record("jobLeased", jobId="job1", attemptId="att1", workerId="w1")
    state.record("heartbeat", jobId="job1", attemptId="att1")
    state.record("terminal", jobId="job1", attemptId="att1", kind="complete")

    report = build_report(state)
    assert report["summary"] == "PASS"
    assert all(check["passed"] for check in report["checks"])


def test_missing_required_scanner_field_fails_shape_check():
    state = ConformanceState()
    state.record("connect", scannerId="tool", version="1.0", scanner={"id": "tool"})  # missing name/targetTypes/supportedChecks
    report = build_report(state)
    shape_check = next(c for c in report["checks"] if c["id"] == "scanner-definition-shape")
    assert shape_check["passed"] is False
