# AISIF Conformance Kit

Standard-library only (no `pip install` required). Lets a runner author, in
any language, validate their implementation against
[PROTOCOL.md](../PROTOCOL.md) without needing a real platform backend.

Because a conformant runner never accepts inbound connections, this kit
cannot poll a runner directly — instead `mock_server` plays the platform
role, and `test_kit` observes what the runner-under-test does as a client of
that mock server.

## Usage

```bash
# Terminal 1: start the mock platform
python -m conformance.mock_server --port 8088

# Terminal 2: point your runner at it
AISIF_API_URL=http://localhost:8088 AISIF_RUNNER_TOKEN=test-token \
  python my_runner.py   # or: go run ./cmd/my-runner, node runner.js, ...

# Terminal 3: check what happened
python -m conformance.test_kit --api-url http://localhost:8088
```

Exit code is `0` only if every check passes and the seeded job reached
`succeeded`.

## Self-test (no external runner needed)

```bash
python -m conformance.test_kit --self-test
```

Runs the mock server plus a tiny in-process fake runner, end to end. Useful
in CI to prove the conformance kit itself hasn't regressed.

## Test-only endpoints

`mock_server` exposes a few endpoints under `/_test/*` that are **not** part
of the AISIF protocol — a real platform has no equivalent:

| Endpoint | Purpose |
|---|---|
| `POST /_test/jobs` | Seed a synthetic queued job for a connected scanner |
| `GET /_test/jobs/{id}` | Inspect a job's current state |
| `GET /_test/scanners` | List currently connected scanners |
| `GET /_test/report` | Pass/fail checklist derived from observed protocol events |
| `POST /_test/reset` | Clear all in-memory state |

## What this does NOT verify

- **Idempotent retries** of `complete`/`fail` are exercised by the mock
  server's own test suite (`conformance/tests/`), but `test_kit` does not
  currently force your runner to retry — that would require injecting a
  transient network failure, which is out of scope for v0.1.
- **"No inbound ports"** is a property of your runner's deployment, not
  something observable from the platform side; this kit can't verify it,
  it can only tell you whether your runner *needs* an inbound port for the
  parts of the protocol it exercises (it never should).
