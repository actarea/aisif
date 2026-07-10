#!/usr/bin/env bash
# Codegen smoke test: proves spec/openapi.yaml stays codegen-friendly for at
# least two independent toolchains (Go via oapi-codegen, TypeScript via
# openapi-typescript). This does not test runtime behavior, only that
# codegen succeeds and the output compiles/typechecks.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="$ROOT_DIR/codegen/smoke-test/generated"
BUNDLED="$OUT_DIR/bundled.yaml"

rm -rf "$OUT_DIR"
mkdir -p "$OUT_DIR/go" "$OUT_DIR/ts"

echo "== bundling spec =="
npx --yes @redocly/cli@latest bundle "$ROOT_DIR/spec/openapi.yaml" -o "$BUNDLED"

echo "== linting spec =="
npx --yes @redocly/cli@latest lint "$ROOT_DIR/spec/openapi.yaml"

echo "== generating Go client (oapi-codegen) =="
if ! command -v oapi-codegen >/dev/null 2>&1; then
  echo "installing oapi-codegen..."
  GOBIN="$(go env GOPATH)/bin" go install github.com/oapi-codegen/oapi-codegen/v2/cmd/oapi-codegen@latest
  export PATH="$(go env GOPATH)/bin:$PATH"
fi
oapi-codegen -generate types,client -package aisifclient "$BUNDLED" > "$OUT_DIR/go/client.go"
(
  cd "$OUT_DIR/go"
  cat > go.mod <<'EOF'
module aisif-codegen-smoke-test

go 1.24
EOF
  go mod tidy
  go build ./...
)
echo "Go client OK"

echo "== generating TypeScript types (openapi-typescript) =="
npx --yes openapi-typescript@latest "$ROOT_DIR/spec/openapi.yaml" -o "$OUT_DIR/ts/schema.d.ts"
npx --yes typescript@latest --noEmit --strict "$OUT_DIR/ts/schema.d.ts"
echo "TypeScript types OK"

echo "== all codegen smoke tests passed =="
