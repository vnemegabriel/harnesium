# ADR-0006: Fresh-context outer loop with an append-only JSONL ledger

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `bin/loop.py`, `workflows/implement_critic_gate.py`

## Context

Long tasks inside one agent session suffer context rot: early constraints are
forgotten, and the agent argues with its own past output.

## Decision

Multi-round work runs as separate headless agent invocations (`claude -p` /
`agy -p` or Antigravity sub-agents). State between rounds is only the spec, the
tail of `ledger.jsonl`, and the last oracle output. A deterministic oracle
command decides `ACCEPT`/`REJECT`; reject and round caps escalate to the human.

## Alternatives considered

- **Single long session with summaries** — cheaper, but summarization is lossy and unverifiable.
- **Database / structured state store** — queryable, but adds a dependency (ADR-0001) and hides state from `git diff`.

## Consequences

- Positive: each round is reproducible from the ledger; the oracle, not the model, decides success.
- Negative: the ledger records verdicts but not diffs, so a round cannot be replayed or reverted from the ledger alone.
- Negative: `bin/loop.py` hypotheses are synthetic (`round-N against spec`), so the ledger carries little reasoning.
- Negative: two implementations (`loop.py`, the workflow) share the ledger format by convention only.
