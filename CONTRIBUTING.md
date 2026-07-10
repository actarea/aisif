# Contributing to AISIF

Thanks for considering a contribution. AISIF is the shared contract between
AI security tools and the platforms that orchestrate them, so changes here
affect every integrator — please read this before opening a PR.

## What lives here vs. what doesn't

This repository holds the **integration layer only**:

- the wire protocol (`spec/openapi.yaml`)
- the results/capabilities schemas (`spec/schemas/`)
- taxonomy mappings (`taxonomies/`)
- the reference Python SDK (`sdk/python/`)
- the conformance test kit (`conformance/`)
- minimal example integrations (`examples/`)

It does **not** hold any specific platform's backend, auth, billing, or UI.
If your change is about how a specific platform stores runs/findings in its
own database, it likely belongs in that platform's own repository instead.

## Changing the protocol or schemas

Any change to `spec/openapi.yaml` or `spec/schemas/*.json` is a contract
change and needs extra care:

1. Open an issue first describing the use case, unless it's a typo/doc fix.
2. Additive changes (new optional field, new optional endpoint) are usually
   fine in a minor/patch release.
3. Breaking changes (removing/renaming a required field, changing a type,
   changing enum values) require a new schema version (e.g.
   `aisif.scanner-result.v1` → `v2`) and a deprecation window documented in
   `PROTOCOL.md`. We do not silently break `v1` consumers.
4. Update `spec/openapi.yaml` examples and any affected JSON Schema in the
   same PR — they must stay in sync (checked in CI via `spec-lint.yml`).
5. If you add or rename a `checkId`, also update `taxonomies/*.json` — every
   `checkId` should have an explicit mapping entry, even if the mapping is
   `null` ("no direct equivalent in this taxonomy") rather than omitted.
6. `spec/openapi.yaml` targets **OpenAPI 3.0.3**, deliberately, for broad
   codegen compatibility (see `codegen/smoke-test/README.md` for why 3.1 was
   rejected). Its `components/schemas` are hand-maintained OAS-flavored
   mirrors of the canonical, standalone JSON Schemas in `spec/schemas/*.json`
   — update both together. Avoid naming a schema `{operationId}Response`
   (collides with generated client wrapper types in some Go generators).
   Run `codegen/smoke-test/generate.sh` after any spec change.

## Changing the SDK (`sdk/python/`)

- Keep it dependency-free (standard library only). This is a deliberate
  constraint: it keeps the SDK trivially installable inside minimal tool
  containers.
- Add/adjust unit tests under `sdk/python/tests/`.
- If your change affects wire behavior (retries, heartbeat timing, payload
  shape), it should be reflected in `PROTOCOL.md` too, since other languages
  rely on that document, not on reading this SDK's source.

## Adding an example integration

Examples in `examples/` should be runnable with `docker build` and minimal
setup, and should not require any private/paid API to demonstrate the
protocol handshake (a public dummy target or `httpbin`-style stub is fine).

## Running the checks locally

```bash
# Python SDK unit tests
cd sdk/python && python -m pytest

# Conformance self-test (mock server validates itself)
python -m conformance.test_kit --self-test

# OpenAPI lint (requires npx / Node.js)
npx @stoplight/spectral-cli lint spec/openapi.yaml
```

## Code of conduct

Be respectful, assume good faith, and keep discussion focused on technical
merit. Maintainers may close issues/PRs that are off-topic for an
integration-layer repository (e.g. platform-specific feature requests).
