# ADR-0009: Versioned architecture record maintained by an archivist subagent

- **Status:** Proposed
- **Date:** 2026-12-07
- **Refs:** `docs/arch/`, `.claude/agents/archivist.md`, `tools/archcheck.py`

## Context

Several agent sessions change the code in parallel. Decisions made in chat or in
PR threads are lost; agents re-derive or reverse them. Harnesium's own premise is
that prose memory decays unless it is versioned and checked.

## Decision

Keep architecture state, change history, and decisions in `docs/arch/` in the
repo. A Claude Code subagent (`archivist`) reconciles them against `main` using
the procedure in `METHODOLOGY.md`, advancing a cursor in `state.json`.
`tools/archcheck.py` checks structural consistency deterministically.

## Alternatives considered

- **External wiki / Notion** — richer editing, but not versioned with the code and invisible to agents working in the repo.
- **Agent-private memory (e.g. Claude project memory)** — convenient, but runtime-specific and unreviewable in PRs.
- **ADRs only** — captures "why" but not current state or change history.

## Consequences

- Positive: any runtime or human reads the same record; changes to it are reviewed in PRs.
- Negative: semantic drift is only caught when someone runs `/arch-sync`; `archcheck.py` catches structure, not truth.
- Negative: retroactive ADRs 0001–0008 are reconstructions from code, not recorded intent.
