# ADR-0005: Hash-gated, glob-scoped Stop gate with retry cap

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `engine/gates.py:evaluate_stop`

## Context

Agents declare "done" early. Running the full verification on every Stop is
too slow for interactive use; running nothing lets broken work through.

## Decision

On Stop, hash `HEAD` + diff + changed file contents. If equal to the last green
signature, allow immediately. Otherwise run only checks and gates whose globs
match changed files, within `stop_budget_seconds` (default 60). On failure,
block with the failure tail up to `stop_max_retries` (default 2), then release
(`escalate`).

## Alternatives considered

- **Always run all gates** — simple, too slow.
- **Block until green with no cap** — guarantees quality, risks infinite agent loops and token burn.
- **mtime-based change detection** — cheaper, but unreliable across checkouts and tools.

## Consequences

- Positive: unchanged turns cost < 100 ms; agents get concrete failure output to fix.
- Negative: after the cap, broken work is released and the human is not told (see ARCHITECTURE gap 2).
- Negative: gates skipped for budget still allow the signature to be marked green (gap 4).
- Negative: heavy suites do not fit the 60 s inner loop and must live in the outer loop or CI.
