# ADR-0008: Fail open on unknown events, malformed input, and internal errors

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `bin/hook.py:main`, `engine/config.py:_load_json`

## Context

A hook that blocks on its own bugs can brick every agent session. A hook that
allows on its own bugs is a guard that disappears exactly when misconfigured.

## Decision (as implemented)

Malformed stdin becomes `{}`; unknown events return allow; unreadable JSON
config files are treated as empty; an uncaught exception exits with code 1,
which Claude Code treats as a non-blocking error.

## Alternatives considered

- **Fail closed for PreToolUse** — safer for clean-room and HPC profiles, at the cost of blocking all tools when the hook breaks.
- **Fail closed only when a repo manifest exists but is invalid** — targets the misconfiguration case without affecting unrelated repos.

## Consequences

- Positive: Harnesium bugs never stop a user's agent.
- Negative: the guard silently vanishes on a typo in `harness.json` or a crash, which contradicts the "fail-loud" promise for users who rely on clean-room or HPC protections.
- Negative: there is no health signal; nothing reports that the hook is degraded.

This ADR records current behavior. It is the strongest candidate for a superseding decision.
