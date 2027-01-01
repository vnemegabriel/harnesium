# ADR-0001: Python 3 standard library only

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `engine/`, `bin/`, `workflows/`; README "zero-dependency"

## Context

The hook runs on every tool call of every agent session, on machines Harnesium
does not control (laptops, HPC login nodes, clean-room hosts). Any install step
or import failure disables the guard.

## Decision

`engine/`, `bin/` and `workflows/` import only the Python 3 standard library.
No `requirements.txt`, no packaging step; a clone plus `python3` is enough.

## Alternatives considered

- **pydantic / jsonschema for config validation** — better errors, but adds an install step on locked-down hosts.
- **Compiled binary (Go/Rust)** — faster cold start and no interpreter dependency, but raises the contribution bar for the engineering users the profiles target.

## Consequences

- Positive: trivially portable; auditable in an afternoon (~1.7k lines).
- Negative: config is validated by hand, so malformed manifests degrade silently to defaults (`engine/config.py:_load_json` returns `{}`).
- Negative: Python interpreter start-up (~30–60 ms) is paid on every tool call.
