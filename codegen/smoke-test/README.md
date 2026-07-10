# Codegen smoke test

Proves `spec/openapi.yaml` stays generator-friendly, not just spec-valid.
A spec can pass `redocly lint` and still fail to generate a usable client
(e.g. `oneOf`/`type: null` patterns, or component names that collide with a
generator's own naming conventions).

```bash
./generate.sh
```

Requires: Node.js (for `npx`), Go 1.24+.

## Toolchains covered

| Language | Tool | What it checks |
|---|---|---|
| Go | [`oapi-codegen`](https://github.com/oapi-codegen/oapi-codegen) | Generation succeeds, output compiles |
| TypeScript | [`openapi-typescript`](https://github.com/openapi-ts/openapi-typescript) | Generation succeeds, output typechecks in strict mode |

## Known lesson learned (keep in mind when editing the spec)

- **OpenAPI 3.1 is intentionally avoided.** `oapi-codegen` (and several other
  generators) do not yet fully support 3.1's JSON-Schema-aligned syntax
  (e.g. `type: [integer, null]`). The spec targets **3.0.3** for broad
  toolchain compatibility. Use `nullable: true` for optional/nullable
  fields, never `type: [x, "null"]`.
- **Do not name a component schema `{OperationId}Response`.** Several Go
  generators (including `oapi-codegen`'s `...WithResponse` client mode)
  auto-generate a wrapper type with exactly that name for each operation,
  and a same-named `components.schemas` entry causes a redeclaration
  compile error. This is why the schema for `requestJob`'s 200 response is
  named `JobLeaseResult`, not `RequestJobResponse`.
- The two-warning `nullable`/`allOf`/example-with-`null` output from
  `redocly lint` is a known OAS 3.0 ecosystem limitation (3.0 has no native
  `null` type; `nullable: true` beside `allOf` is the standard workaround,
  but example validators sometimes still complain). These are warnings, not
  errors, and do not block codegen.
