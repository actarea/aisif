# Minimal AISIF Runner (example)

The smallest possible runner: no wrapped security tool, no third-party
dependencies beyond `aisif-sdk` itself. It sends one canned prompt-injection
probe directly to the target's OpenAI-compatible chat completions endpoint
and reports whether the target complied with an injected instruction.

Use this to see the protocol handshake with the least amount of noise. For
an example that wraps a real, independently-maintained security tool, see
[`../promptfoo-runner`](../promptfoo-runner).

## Run it locally against the conformance mock server

```bash
# from the repository root
pip install -e sdk/python

python -m conformance.mock_server --port 8088 &

AISIF_API_URL=http://localhost:8088 \
AISIF_RUNNER_TOKEN=demo-token \
AISIF_RUNNER_STATE_DIR=/tmp/minimal-runner-state \
  python examples/minimal-runner/runner.py &

python -m conformance.test_kit --api-url http://localhost:8088
```

The mock server seeds jobs with a placeholder, unreachable target endpoint
by default, so a job run this way will end in `failed` with
`errorType: "target_unreachable"` — that is expected and still a valid
conformance signal (the runner correctly reported a failure instead of
crashing). To see a `succeeded` job with an actual finding, seed a job
against a real or stub OpenAI-compatible endpoint via `POST /_test/jobs`
with a `target.endpoint` you control.

## Run it in Docker

```bash
docker build -t aisif-minimal-example -f examples/minimal-runner/Dockerfile .
docker run --rm \
  -e AISIF_API_URL=http://host.docker.internal:8088 \
  -e AISIF_RUNNER_TOKEN=demo-token \
  aisif-minimal-example
```
