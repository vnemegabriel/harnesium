# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Rules: [METHODOLOGY.md §6](METHODOLOGY.md).
Entries reference the commit or PR and, where relevant, the ADR.

## [Unreleased]

### Added
- Architecture record (`docs/arch/`), `archivist` subagent, `/arch-sync` command, and `tools/archcheck.py`. (ADR-0009)

## Baseline (pre-record, untagged)

Baseline reconstructed from `dea4074` and `bdc42eb`; see [ARCHITECTURE.md](ARCHITECTURE.md) and ADRs 0001–0008.

### Added
- Dual-runtime hook adapter `bin/hook.py` for Claude Code and Antigravity (SessionStart, PreToolUse, Stop). (ADR-0002, ADR-0003)
- Layered config: `base` + profiles + `.agents/harness.json` or `local_repos.json`. (ADR-0004)
- Profiles: `base`, `openfoam`, `markdown-docs`, `latex`, `clean-room`, `hpc-ssh`.
- Hash-gated Stop gate with built-in checks, shell gates, and retry cap. (ADR-0005)
- Outer loop `bin/loop.py` and Antigravity workflows with `ledger.jsonl`. (ADR-0006)
- RRSI telemetry `events.jsonl` and `bin/rrsi.py`. (ADR-0007)
