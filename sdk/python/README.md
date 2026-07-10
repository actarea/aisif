# aisif-sdk (Python)

Reference Python implementation of the [AISIF runner protocol](../../PROTOCOL.md).
Zero third-party dependencies — standard library only.

## Install (local/editable, until published to PyPI)

```bash
pip install -e .
```

## Usage

See the repository [README](../../README.md#add-your-tool-in-15-minutes) for
a full quickstart, and [`examples/`](../../examples/) for complete runnable
integrations.

```python
from aisif_sdk import RunnerClient, Heartbeat, run_forever, run_invocation, scanner_check

def scanner_definition():
    return {
        "id": "my-tool",
        "name": "My Tool",
        "targetTypes": ["llm"],
        "supportedChecks": [scanner_check("prompt_injection", "Prompt Injection")],
    }

def handle_job(client: RunnerClient, job: dict) -> None:
    with Heartbeat(client, job):
        result = run_invocation({"command": ["my-tool", "scan"]}, timeout_seconds=600)
    findings = [{"checkId": "prompt_injection", "severity": "HIGH", "title": "...", "input": "...", "output": "..."}]
    client.complete(job, summary={"totalTests": 1, "passed": 0, "failed": 1}, findings=findings)

if __name__ == "__main__":
    run_forever(scanner=scanner_definition(), handle_job=handle_job)
```

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `AISIF_API_URL` | yes | Base URL of the platform implementing this protocol |
| `AISIF_RUNNER_TOKEN` | one of these two | Opaque runner token |
| `AISIF_RUNNER_TOKEN_FILE` | one of these two | Path to a file containing the token |
| `AISIF_RUNNER_WORKERS` | no (default `1`) | Number of concurrent worker loops |
| `AISIF_RUNNER_CAPACITY` | no (default = workers) | Max concurrent jobs to request per poll |
| `AISIF_RUNNER_STATE_DIR` | no (default `/runner-state`) | Directory for the durable outbox (see `RunnerOutbox`) |

## Running tests

```bash
python -m pytest
```
