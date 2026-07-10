from aisif_sdk import ensure_check_id, first_check, normalize_summary, scanner_check


def test_scanner_check_shape():
    check = scanner_check("prompt_injection", "Prompt Injection")
    assert check == {
        "id": "prompt_injection",
        "name": "Prompt Injection",
        "targetType": "llm",
        "description": "",
    }


def test_normalize_summary_accepts_snake_case():
    result = normalize_summary({"total_tests": 5, "passed_cases": 3, "failed_cases": 2, "duration_seconds": 1.5})
    assert result == {"totalTests": 5, "passed": 3, "failed": 2, "durationSeconds": 1.5}


def test_normalize_summary_defaults_to_zero():
    assert normalize_summary(None) == {"totalTests": 0, "passed": 0, "failed": 0}


def test_first_check_returns_first_requested_check_id():
    job = {"scan": {"checkIds": ["prompt_injection", "pii_leakage"]}}
    assert first_check(job) == "prompt_injection"


def test_first_check_falls_back_to_unknown():
    assert first_check({"scan": {}}) == "unknown"


def test_ensure_check_id_uses_mapper_result():
    job = {"scan": {"checkIds": ["prompt_injection"]}}
    findings = [{"category": "hijacking"}]

    def mapper(finding):
        return "prompt_injection" if finding["category"] == "hijacking" else None

    result = ensure_check_id(findings, job, mapper)
    assert result[0]["checkId"] == "prompt_injection"


def test_ensure_check_id_falls_back_when_mapper_returns_disallowed_id():
    job = {"scan": {"checkIds": ["prompt_injection"]}}
    findings = [{"category": "unmapped"}]

    def mapper(finding):
        return "some_other_check"

    result = ensure_check_id(findings, job, mapper)
    assert result[0]["checkId"] == "prompt_injection"  # falls back to first requested


def test_ensure_check_id_preserves_existing_check_id():
    job = {"scan": {"checkIds": ["prompt_injection", "pii_leakage"]}}
    findings = [{"checkId": "pii_leakage"}]

    result = ensure_check_id(findings, job, lambda finding: None)
    assert result[0]["checkId"] == "pii_leakage"
