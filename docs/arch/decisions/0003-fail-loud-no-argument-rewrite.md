# ADR-0003: Fail loud; never rewrite tool arguments

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `engine/guard.py:evaluate_pre_tool`; README "zero silent argument rewriting"

## Context

Hooks can mutate tool input (e.g. strip a flag, redirect a path). Silent
mutation makes the agent's model of what it did diverge from what happened.

## Decision

PreToolUse returns only `allow`, `deny` (with reason), or `force_ask` (human
confirms). Stop returns `allow` or `continue` (with failure output). Arguments
pass through unchanged.

## Alternatives considered

- **Auto-correcting rewrites** (e.g. prefix `LC_ALL=C` to `awk`) — fewer round-trips, but invisible to the agent and unreviewable.

## Consequences

- Positive: every intervention is visible in the transcript and in `events.jsonl`; the agent can self-correct from the reason text.
- Negative: costs an extra agent turn per denial, and a deny reason is advisory text the agent may route around (e.g. using shell redirection instead of a denied `Write`).
