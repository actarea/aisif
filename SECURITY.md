# Security Policy

AISIF is a protocol/schema/SDK repository, not a running service — most
"security issues" here are protocol design flaws rather than exploitable
vulnerabilities in a live deployment. We still want to hear about them.

## Reporting a vulnerability or protocol weakness

Please report privately rather than opening a public issue if the report
covers any of the following:

- A way for a runner token holder to escalate access beyond its own
  lease/job (e.g. bypassing the lease-token ownership check described in
  `PROTOCOL.md`).
- A flaw in the idempotency/replay design that would let a stale or replayed
  `complete`/`fail` payload corrupt another job's result.
- A weakness in the reference Python SDK (`sdk/python/`) that would let a
  malicious job payload lead to command injection, path traversal, or
  arbitrary file write on the runner host (e.g. via `run_invocation`'s
  workspace file handling).

Please use GitHub's private vulnerability reporting: open this repository's
**Security** tab and click **"Report a vulnerability"** (or go directly to
the [Security Advisories](../../security/advisories/new) page). Include a
description, reproduction steps, and the affected version/commit. We aim to
acknowledge within 5 business days.

## Out of scope

- Vulnerabilities in third-party tools wrapped by `examples/` (report those
  upstream, e.g. to the Promptfoo project).
- Vulnerabilities in a specific platform's backend implementation of this
  protocol (report those to that platform's own repository).
