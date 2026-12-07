# ADR-0007: Local append-only telemetry for rule pruning (RRSI)

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `engine/telemetry.py`, `bin/rrsi.py`

## Context

Rules accumulate. Without evidence of which rules fire, dead rules are never
removed and the policy becomes noise.

## Decision

Every deny, force_ask, and Stop pass/continue/escalate appends one JSON line to
`HARNESIUM_ROOT/events.jsonl` (gitignored, local only). `bin/rrsi.py prune`
lists profile rule IDs that never fired. Telemetry errors are swallowed.

## Alternatives considered

- **No telemetry** — simplest; no basis for pruning.
- **Remote collection** — cross-user signal, but unacceptable for clean-room and IP-sensitive users.

## Consequences

- Positive: private by default; rule ROI is measurable; profile `id` values become stable public keys.
- Negative: `allow` decisions are not logged, so false negatives (things that should have been blocked) are invisible; "never fired" is not the same as "useless".
- Negative: unbounded file growth and no locking across concurrent sessions.
