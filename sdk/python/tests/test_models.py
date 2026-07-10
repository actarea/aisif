import pytest

from aisif_sdk import FindingValidationError, validate_finding


def test_validate_finding_requires_check_id():
    with pytest.raises(FindingValidationError):
        validate_finding({}, allowed_check_ids={"prompt_injection"})


def test_validate_finding_rejects_foreign_check_id():
    with pytest.raises(FindingValidationError):
        validate_finding({"checkId": "not_requested"}, allowed_check_ids={"prompt_injection"})


def test_validate_finding_accepts_allowed_check_id():
    validate_finding({"checkId": "prompt_injection"}, allowed_check_ids={"prompt_injection"})


def test_validate_finding_accepts_snake_case_alias():
    validate_finding({"check_id": "prompt_injection"}, allowed_check_ids={"prompt_injection"})


def test_validate_finding_allows_anything_when_no_restriction_given():
    validate_finding({"checkId": "anything"}, allowed_check_ids=set())


def test_validate_finding_rejects_non_dict():
    with pytest.raises(FindingValidationError):
        validate_finding("not-a-dict", allowed_check_ids=set())  # type: ignore[arg-type]
