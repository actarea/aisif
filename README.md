# AISIF — AI Security Interchange Format & Runner Protocol

**AISIF** is an open, vendor-neutral integration layer for plugging third-party
AI red-teaming and AI-defense tools (attack scanners, jailbreak detectors,
guardrails evaluators, etc.) into a scanning platform.

It is made of three parts that can be adopted independently:

1. **A wire protocol** (`spec/openapi.yaml`) — how a scanner tool registers
   its capabilities, leases work, and reports results, over plain HTTPS/JSON.
   No inbound ports, no webhooks required on the tool side.
2. **A results schema** (`spec/schemas/aisif-scanner-result.v1.json`) — a
   SARIF-inspired, versioned JSON Schema for reporting AI security findings,
   with cross-references to [OWASP LLM Top 10](taxonomies/owasp-llm-top10-2025.json)
   and [MITRE ATLAS](taxonomies/mitre-atlas.json).
3. **A reference Python SDK** (`sdk/python/`) plus a **conformance test kit**
   (`conformance/`) so you can validate a runner written in *any* language
   against the protocol without running the full backend.

If you maintain a security scanner, red-teaming tool, or guardrail/detector
for LLMs, agents, or MCP servers, AISIF lets you plug it into any compatible
platform (such as [Actarea Arena](https://github.com/actarea/airedteaming))
without knowing anything about that platform's internals — and without
opening a single inbound port.

## Why pull, not push

A tool implementing AISIF never receives inbound HTTP requests. Instead it:

1. Connects outbound and registers what it can do (`POST /aisif/v1/connect`).
2. Polls for work (`POST /aisif/v1/jobs/request`), long-poll style.
3. Sends heartbeats while it runs its own scan logic.
4. Reports a normalized result (`POST /aisif/v1/jobs/{id}/complete` or `/fail`).

This means a tool can run anywhere — behind NAT, inside a customer's private
network, in a CI job — with zero exposed surface area. See [PROTOCOL.md](PROTOCOL.md)
for the full lifecycle, retry, and idempotency rules.

## Add your tool in 15 minutes

```bash
pip install -e sdk/python   # local editable install, PyPI release coming later
```

```python
# my_tool_runner.py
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

    findings = [{
        "checkId": "prompt_injection",
        "severity": "HIGH",
        "category": "prompt_injection",
        "title": "Example finding",
        "input": "...",
        "output": "...",
    }]
    client.complete(job, summary={"totalTests": 1, "passed": 0, "failed": 1}, findings=findings)

if __name__ == "__main__":
    run_forever(scanner=scanner_definition(), handle_job=handle_job)
```

Set `AISIF_API_URL` and `AISIF_RUNNER_TOKEN` (or `AISIF_RUNNER_TOKEN_FILE`),
run the script, and validate it against the bundled mock server (see
`conformance/` — built in a later step of this repository's setup):

```bash
python -m conformance.mock_server &
AISIF_API_URL=http://localhost:8088 AISIF_RUNNER_TOKEN=test-token python my_tool_runner.py &
python -m conformance.test_kit --api-url http://localhost:8088
```

Not using Python? The protocol is plain HTTPS/JSON — generate a client for
your language directly from [`spec/openapi.yaml`](spec/openapi.yaml) with
[openapi-generator](https://openapi-generator.tech/), then implement the
runtime loop described in [PROTOCOL.md](PROTOCOL.md#runner-runtime-algorithm).

## Repository layout

| Path | Purpose |
|---|---|
| `spec/openapi.yaml` | Machine-readable protocol contract (endpoints, auth, schemas) |
| `spec/schemas/` | Standalone JSON Schemas for scanner capabilities and results |
| `taxonomies/` | `checkId` → OWASP LLM Top 10 / MITRE ATLAS mappings |
| `PROTOCOL.md` | Human-readable lifecycle, retry, and runtime semantics |
| `sdk/python/` | Reference Python SDK (`aisif-sdk`) |
| `conformance/` | Mock server + conformance test CLI, for any-language runners |
| `examples/` | Reference integrations (Promptfoo wrapper, minimal runner) |

## Status

Early, `v0.x`. The wire schema (`aisif.scanner-result.v1`) and protocol paths
(`/aisif/v1/*`) are stable enough to build against, but breaking changes are
still possible before `v1.0`. See [CHANGELOG.md](CHANGELOG.md).

## License

Apache License 2.0 — see [LICENSE](LICENSE).
