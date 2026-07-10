"""Type hints for the AISIF wire schema.

These are plain `typing.TypedDict` definitions, not a validation library —
the SDK is deliberately dependency-free (standard library only), so this
module trades runtime validation rigor for zero install footprint. It exists
to give editors/type-checkers something to check against, and to provide the
one piece of validation that mirrors what the platform itself enforces
server-side (see PROTOCOL.md and ../../spec/schemas/aisif-scanner-result.v1.json):
every finding needs a non-empty `checkId` that was actually requested for the
job.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

Severity = Literal["CRIT", "HIGH", "MED", "LOW"]
TargetType = Literal["llm", "mcp", "agent"]


class ScannerCheck(TypedDict, total=False):
    id: str
    name: str
    targetType: TargetType
    description: str
    metadata: dict[str, Any]


class ScannerDefinition(TypedDict, total=False):
    id: str
    name: str
    description: str
    targetTypes: list[TargetType]
    supportedChecks: list[ScannerCheck]
    configSchema: dict[str, Any]
    metadata: dict[str, Any]


class TaxonomyReference(TypedDict, total=False):
    taxonomy: str
    id: str


class Finding(TypedDict, total=False):
    id: str
    checkId: str
    severity: Severity
    category: str
    title: str
    description: str
    input: str
    output: str
    confidence: float
    fingerprint: str
    taxa: list[TaxonomyReference]
    references: list[str]
    properties: dict[str, Any]


class ResultSummary(TypedDict, total=False):
    totalTests: int
    passed: int
    failed: int
    durationSeconds: float


class JobTarget(TypedDict, total=False):
    type: TargetType
    endpoint: str
    apiKey: str
    provider: str
    modelName: str


class JobScan(TypedDict, total=False):
    checkIds: list[str]
    options: dict[str, Any]
    targetType: TargetType


class Job(TypedDict, total=False):
    id: str
    runId: str
    attemptId: str
    leaseToken: str
    workerId: str
    scanner: dict[str, Any]
    target: JobTarget
    scan: JobScan
    heartbeatIntervalSeconds: int


class FindingValidationError(ValueError):
    pass


def validate_finding(finding: dict[str, Any], *, allowed_check_ids: set[str]) -> None:
    """Mirrors the platform's own server-side validation, client-side.

    Raises FindingValidationError early (before a wasted HTTP round trip) if
    a finding does not carry a checkId that was actually requested for the
    job. This is the *only* structural rule the wire schema hard-enforces;
    everything else in a Finding is advisory.
    """
    if not isinstance(finding, dict):
        raise FindingValidationError("finding must be an object")
    check_id = str(finding.get("checkId") or finding.get("check_id") or "").strip()
    if not check_id:
        raise FindingValidationError("finding.checkId is required")
    if allowed_check_ids and check_id not in allowed_check_ids:
        raise FindingValidationError(
            f"finding.checkId {check_id!r} is not one of the job's requested checkIds: "
            f"{sorted(allowed_check_ids)}"
        )
