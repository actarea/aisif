"""Reference Python SDK for the AISIF runner protocol.

Zero third-party dependencies by design — see CONTRIBUTING.md. If you are
implementing a runner in another language, this package is a reference for
behavior, not a requirement: build against spec/openapi.yaml and PROTOCOL.md
instead of porting this code.
"""

from .client import AisifAPIError, RunnerClient, RunnerOutbox
from .models import (
    Finding,
    FindingValidationError,
    Job,
    ResultSummary,
    ScannerCheck,
    ScannerDefinition,
    validate_finding,
)
from .runtime import (
    Heartbeat,
    ensure_check_id,
    first_check,
    normalize_summary,
    run_forever,
    run_invocation,
    scanner_check,
)

__version__ = "0.1.0"

__all__ = [
    "AisifAPIError",
    "RunnerClient",
    "RunnerOutbox",
    "Finding",
    "FindingValidationError",
    "Job",
    "ResultSummary",
    "ScannerCheck",
    "ScannerDefinition",
    "validate_finding",
    "Heartbeat",
    "ensure_check_id",
    "first_check",
    "normalize_summary",
    "run_forever",
    "run_invocation",
    "scanner_check",
    "__version__",
]
