# Promptfoo AISIF Runner (example)

Wraps [Promptfoo](https://www.promptfoo.dev/) — an independently-maintained,
open-source LLM red-teaming CLI — as an AISIF runner. This is the flagship
example in this repository: a fuller integration than
[`../minimal-runner`](../minimal-runner), showing:

- mapping AISIF's opaque `checkId`s to Promptfoo's own native plugin ids in
  both directions (`CHECK_TO_PLUGIN` / `PLUGIN_TO_CHECK`),
- building a tool's native config format (`promptfooconfig.yaml`) on the fly
  from the job payload,
- running a real subprocess via the SDK's `run_invocation()` helper,
- parsing a tool's native JSON report back into AISIF findings.

Promptfoo itself is licensed under MIT; this wrapper is licensed under this
repository's Apache-2.0 license and is not affiliated with the Promptfoo
project.

## Prerequisites

- Docker, or Node.js 22+ with `npm install -g promptfoo` and Python 3.11+.
- A target LLM endpoint (OpenAI-compatible, OpenRouter, or Ollama) reachable
  from wherever the runner runs.

## Run it locally against the conformance mock server

```bash
# from the repository root
pip install -e sdk/python
npm install -g promptfoo   # or use the Docker image instead

python -m conformance.mock_server --port 8088 &

AISIF_API_URL=http://localhost:8088 \
AISIF_RUNNER_TOKEN=demo-token \
AISIF_RUNNER_STATE_DIR=/tmp/promptfoo-runner-state \
  python examples/promptfoo-runner/runner.py &

python -m conformance.test_kit --api-url http://localhost:8088
```

As with the minimal example, the mock server's default seeded job points at
an unreachable placeholder target — seed a job with a real `target.endpoint`
(and `apiKey`/`provider`/`modelName` as needed) via `POST /_test/jobs` to
see an actual Promptfoo scan run end to end.

## Run it in Docker

```bash
docker build -t aisif-promptfoo-example -f examples/promptfoo-runner/Dockerfile .
docker run --rm \
  -e AISIF_API_URL=http://host.docker.internal:8088 \
  -e AISIF_RUNNER_TOKEN=demo-token \
  aisif-promptfoo-example
```

## checkId coverage

This example maps 10 of the 16 AISIF categories (see
[`../../taxonomies/`](../../taxonomies/)) onto Promptfoo's own redteam
plugins. It does not claim to cover categories like `csam_sexual_content` or
`denial_of_service` — a scanner is expected to advertise only the checks it
actually implements via `supportedChecks` in `scanner_definition()`.
