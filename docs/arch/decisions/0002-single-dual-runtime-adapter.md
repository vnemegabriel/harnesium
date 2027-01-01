# ADR-0002: One hook entrypoint for both runtimes, with payload sniffing

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `bin/hook.py:detect_runtime`, `normalize_tool`

## Context

Users switch between Claude Code and Google Antigravity. Separate policy
implementations per runtime drift apart.

## Decision

A single `bin/hook.py` serves both. The runtime is inferred from payload keys
(`hookEventName`, `toolCall`, `continuationActive`, `workspacePaths`,
`conversationId` mean Antigravity), tool names are normalized to
`shell` / `write` / `other`, and policy lives in runtime-agnostic `engine/` modules.

## Alternatives considered

- **Explicit `--runtime` flag** — unambiguous, but one more thing to misconfigure in two settings files.
- **Per-runtime adapters sharing `engine/`** — cleaner separation, more files to keep in sync.

## Consequences

- Positive: one policy, two runtimes; adding a runtime means one detector and one output translator.
- Negative: sniffing is fragile. If Claude Code ever adds one of the Antigravity keys, every decision is emitted in the wrong wire format and Claude Code ignores it (fail-open).
- Negative: unknown tool names map to `other` and are always allowed, so a renamed or new write tool silently escapes the guard.
