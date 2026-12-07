# ADR-0004: Additive layered configuration with `base` always on

- **Status:** Accepted (retroactive)
- **Date:** 2026-12-07
- **Refs:** dea4074; `engine/config.py:load_config`, `_find_local_repo_override`

## Context

Policy must be reusable across projects (profiles), opt-in per repo, and
attachable to shared repos without committing harness files.

## Decision

Resolved config = `base` + manifest `profiles` (in order) + the manifest. The
manifest comes from `.agents/harness.json`, else the longest matching prefix in
gitignored `HARNESIUM_ROOT/local_repos.json`. List keys union, booleans OR.

## Alternatives considered

- **Override semantics (later layer replaces earlier)** — allows exemptions, but a repo could silently disable `base`.
- **Merge both repo manifest and local override** — more flexible, but two sources of truth for one repo.

## Consequences

- Positive: safety is monotonic: adding a profile can only tighten policy; `base` cannot be turned off from a repo.
- Negative: no way to exempt a single rule for a single repo (e.g. allow `git push` in a sandbox) short of editing the shared profile.
- Negative: when both a committed manifest and a `local_repos.json` entry exist, the local entry is ignored without warning.
- Negative: rule IDs are never namespaced or deduplicated by ID, only by full-object equality.
