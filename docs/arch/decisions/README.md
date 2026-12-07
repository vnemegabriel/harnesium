# Architecture Decision Records

Rules: [METHODOLOGY.md §4–5](../METHODOLOGY.md). Template: [0000-template.md](0000-template.md).

| ADR | Title | Status |
|---|---|---|
| [0001](0001-stdlib-only-python.md) | Python 3 standard library only | Accepted (retroactive) |
| [0002](0002-single-dual-runtime-adapter.md) | One hook entrypoint for both runtimes, with payload sniffing | Accepted (retroactive) |
| [0003](0003-fail-loud-no-argument-rewrite.md) | Fail loud; never rewrite tool arguments | Accepted (retroactive) |
| [0004](0004-additive-layered-config.md) | Additive layered configuration with `base` always on | Accepted (retroactive) |
| [0005](0005-hash-gated-stop-loop.md) | Hash-gated, glob-scoped Stop gate with retry cap | Accepted (retroactive) |
| [0006](0006-fresh-context-outer-loop.md) | Fresh-context outer loop with an append-only JSONL ledger | Accepted (retroactive) |
| [0007](0007-local-rrsi-telemetry.md) | Local append-only telemetry for rule pruning (RRSI) | Accepted (retroactive) |
| [0008](0008-fail-open-on-unknown-input.md) | Fail open on unknown events, malformed input, and internal errors | Accepted (retroactive) |
| [0009](0009-versioned-architecture-record.md) | Versioned architecture record maintained by an archivist subagent | Proposed |
