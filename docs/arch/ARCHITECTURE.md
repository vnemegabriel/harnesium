# Harnesium Architecture (current state)

> Describes `HEAD`. Reconciled through commit recorded in [`state.json`](state.json).
> History: [CHANGELOG](CHANGELOG.md). Rationale: [decisions/](decisions/README.md).
> Rules for editing this file: [METHODOLOGY](METHODOLOGY.md).

## 1. Purpose and boundary

Harnesium is a deterministic policy and verification layer that sits between an
LLM coding agent and the workspace. Agent runtimes (Claude Code, Google
Antigravity) call one hook entrypoint at lifecycle events; Harnesium answers
with a decision. It does not run the agent, hold model credentials, or rewrite
tool arguments. Multi-round orchestration is a separate, optional outer loop.

## 2. Module map

| Path | Responsibility |
|---|---|
| `bin/hook.py` | Single hook entrypoint. Detects runtime and event, normalizes the tool call, dispatches to engine, translates the decision to the runtime's wire format. |
| `bin/loop.py` | Headless outer loop: invokes `claude -p` / `agy -p` per round with fresh context, runs an oracle command, appends `ledger.jsonl`. |
| `bin/rrsi.py` | Reads `events.jsonl`: `summary`, `tail`, `prune` (profile rule IDs never triggered). |
| `engine/__init__.py` | Package marker. |
| `engine/config.py` | Resolves repo root and merges `base` + profiles + repo manifest (or `local_repos.json` override) into one config dict. |
| `engine/guard.py` | `PreToolUse` evaluator: `read_only` and clean-room checks on writes; `deny_shell`, HPC SSH, `force_ask_shell` on shell commands. |
| `engine/gates.py` | `Stop` evaluator: workspace signature, `last_green` skip, built-in checks, shell gates under a time budget, retry cap. |
| `engine/checks.py` | Built-in sub-second checks (`markdown_links`, `openfoam_hygiene`, `latex_unverified_tags`) and glob matching. |
| `engine/session.py` | `SessionStart` summary, hard-capped at 8 lines (repo, profiles, branch, dirty count, `state_files` excerpts, last 2 ledger rows). |
| `engine/telemetry.py` | Append-only `events.jsonl` writer; swallows I/O errors. |
| `workflows/implement_critic_gate.py` | Antigravity `run_workflow` template: implementer, critic, oracle per round, ledger. |
| `workflows/parallel_audit.py` | Antigravity `run_workflow` template: read-only parallel audit of N targets. |
| `profiles/` | Declarative policy presets (`base`, `openfoam`, `markdown-docs`, `latex`, `clean-room`, `hpc-ssh`). |
| `examples/` | Starter `.agents/harness.json` manifests. |
| `tests/test_harness.py` | End-to-end tests driving `bin/hook.py` as a subprocess with both wire formats. |
| `tools/archcheck.py` | Structural consistency check for this architecture record. |
| `docs/architecture-guide.html` | Standalone interactive guide (loads Tailwind from a CDN). |

## 3. Runtime flows

### 3.1 Hook dispatch (`bin/hook.py:main`)

1. Read stdin JSON. Malformed or non-object input becomes `{}`.
2. `detect_runtime`: Antigravity if any of `hookEventName`, `toolCall`,
   `continuationActive`, `workspacePaths`, `conversationId` is present; else Claude Code.
3. `detect_event`: payload field, then `--event`, then shape heuristics, defaulting to `SessionStart`.
4. `load_config(cwd)` (see 3.2).
5. Dispatch to `session` / `guard` / `gates`; unknown events allow.

### 3.2 Configuration resolution (`engine/config.py:load_config`)

- **Repo root:** nearest ancestor with `.agents/harness.json`; else `git rev-parse --show-toplevel`; else the cwd itself.
- **Manifest:** `.agents/harness.json` if present, otherwise the longest-prefix match in `HARNESIUM_ROOT/local_repos.json`. Never both.
- **Layering:** `base` always first, then manifest `profiles` in order, then the manifest itself.
- **Merge semantics:** list keys are de-duplicated unions; `clean_room_enabled` and `hpc_ssh_guard` are logical OR. Nothing can remove or relax a rule from a lower layer. `stop_max_retries` (default 2) and `stop_budget_seconds` (default 60) come from the manifest only.
- `repo_id` = first 12 hex of SHA-1 of the repo root path. Keys state files.

### 3.3 PreToolUse (`engine/guard.py:evaluate_pre_tool`)

Tool names normalize to `shell` (`Bash`, `run_command`), `write` (`Write`, `Edit`,
`MultiEdit`, `NotebookEdit`, `write_file`, `edit_file`), or `other` (always allow).
First match wins.

- **write:** path from `Path` | `file_path` | `notebook_path`. Deny if under any `read_only` prefix (relative entries resolve against repo root). Then, if clean-room is on, deny if any `clean_room_deny_regex` matches path + content (`Content` | `Replacement` | `content` | `new_string`), case-insensitive.
- **shell:** command from `CommandLine` | `command`. Order: `deny_shell` regexes → HPC SSH (`force_ask` unless the remote command is provably read-only and host matches) → `force_ask_shell` regexes.

### 3.4 Stop (`engine/gates.py:evaluate_stop`)

1. Allow on bypass reasons (`USER_CANCELED`, `ERROR`, `MAX_TOKEN_BUDGET_EXCEEDED`, `TERMINAL_CUSTOM_HOOK`), no repo, or not a git repo.
2. Signature = SHA-1 over `HEAD`, `git diff HEAD`, and bytes of changed files (≤512 KiB; else size+mtime), skipping `.git`, `polyMesh`, `postProcessing`, `build`, `processor*`, caches.
3. Signature equals `state/<repo_id>.last_green` → allow. No changed files → mark green, allow.
4. Run matching `builtin_checks` (no budget), then matching `gates` until `stop_budget_seconds` elapses.
5. No failures → mark green, clear retry counter, allow.
6. Failures → `continue` with the failure tails while retries < `stop_max_retries` (min 1); then `escalate` and reset the counter. Retry key: `<session_id>:<repo_id>`, also floored by Antigravity `executionNum`.

### 3.5 Outer loop (`bin/loop.py`, `workflows/`)

Each round builds a prompt from the spec, last 5 ledger rows, and last oracle
tail, calls the agent CLI, runs the oracle, appends a ledger row. `ACCEPT` needs
agent exit 0 and oracle exit 0. Exit codes: `0` accepted, `1` reject cap or
rounds exhausted, `2` missing spec, `3` holdout failed.

## 4. External contracts

### 4.1 Hook wire format

| Event | Claude Code | Antigravity |
|---|---|---|
| SessionStart | summary as plain stdout, exit 0 | `{"injectSteps":[{"systemMessage":{"systemMessage": ...}}]}` |
| PreToolUse allow | exit 0, no output | `{"decision":"allow"}` |
| PreToolUse deny | reason on stderr, **exit 2** | `{"decision":"deny","reason":...}` |
| PreToolUse force_ask | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":...}}`, exit 0 | `{"decision":"force_ask","reason":...}` |
| Stop continue | failures on stderr, **exit 2** | `{"decision":"continue","reason":...}` |
| Stop allow / escalate | exit 0, no output | `{"decision":"allow"}` |

### 4.2 Files

| File | Location | Writer | Format |
|---|---|---|---|
| `.agents/harness.json` | target repo | human | profile list + config keys (see 3.2) |
| `local_repos.json` | `HARNESIUM_ROOT` (gitignored) | human | `{ "<repo path prefix>": <manifest> }` |
| `profiles/*.json` | `HARNESIUM_ROOT` | human | rule lists; rule `id` is a stable key for RRSI |
| `events.jsonl` | `HARNESIUM_ROOT` (gitignored) | `engine/telemetry.py` | `{ts, runtime, event, repo, outcome, rule_id?, detail?}`; deny/force_ask and Stop pass/continue/escalate only |
| `state/<repo_id>.last_green` | `HARNESIUM_ROOT` | `engine/gates.py` | 16-hex signature |
| `state/retries.json` | `HARNESIUM_ROOT` | `engine/gates.py` | `{ "<session>:<repo_id>": n }`, bounded to ~100–200 keys |
| `ledger.jsonl` | target repo (default) | `bin/loop.py`, `workflows/implement_critic_gate.py` | `{ts, round, hypothesis, oracle_cmd, oracle_rc, verdict, ...}` |

### 4.3 Environment

- `HARNESIUM_ROOT`: location of profiles, `local_repos.json`, `state/`, `events.jsonl`. Defaults to the repo checkout.
- Python 3 stdlib only. `git` on `PATH` for repo resolution and Stop gating.

## 5. Invariants

1. No third-party Python dependency in `engine/`, `bin/`, `workflows/`. ([ADR-0001](decisions/0001-stdlib-only-python.md))
2. Harnesium never modifies tool arguments; it only allows, denies, asks, or asks the agent to continue. ([ADR-0003](decisions/0003-fail-loud-no-argument-rewrite.md))
3. `base` is active in every resolved config and cannot be relaxed by a higher layer. ([ADR-0004](decisions/0004-additive-layered-config.md); `engine/config.py:load_config`)
4. An unchanged workspace signature makes Stop return without running checks. (`test_stop_hash_skip_glob_fail_and_retry_cap`)
5. Stop blocks at most `max(1, stop_max_retries)` times per session and repo before releasing. (same test)
6. Telemetry failure never changes a hook decision. (`engine/telemetry.py:record_event`)
7. Tracked files contain no machine-specific home paths. (`test_no_hardcoded_home_paths_in_tracked_files`)

## 6. Known gaps

Evidence is the code at `HEAD`. Remove an entry only with the fixing commit in the CHANGELOG.

1. **Fail-open on hook errors.** Malformed stdin becomes `{}` and an uncaught exception exits 1, which Claude Code treats as non-blocking. A broken config or a crash means no guard. ([ADR-0008](decisions/0008-fail-open-on-unknown-input.md))
2. **Escalation is silent.** On `escalate`, Claude Code gets exit 0 with no output and Antigravity gets `allow`; the human is not told the gate failed. Only `events.jsonl` records it. (`bin/hook.py`, Stop branch)
3. **Write guard coverage.** `MultiEdit` content lives in `edits[]`, which the clean-room scan does not read. Shell redirection (`>`, `tee`, `sed -i`) bypasses `read_only` and clean-room entirely. (`engine/guard.py`)
4. **Budget skip marks green.** When `stop_budget_seconds` runs out, remaining gates are skipped silently; if the executed ones passed, the signature is stored as `last_green`, so the skipped gates never run for that state. (`engine/gates.py`, gates loop)
5. **Holdout never runs.** `bin/loop.py` returns on the first `ACCEPT`, so `accepted_count % holdout_every == 0` is only reachable when `holdout_every == 1`.
6. **Critic sees only unstaged diffs.** `implement_critic_gate.py` passes `git diff` (no `HEAD`, no untracked files) to the critic.
7. **Workflows untested.** They depend on Antigravity-injected globals (`args`, `agent`, `phase`, `log`, `parallel`) and top-level `await`; no test harness stubs them.
8. **Unlocked shared state.** `state/retries.json` and `events.jsonl` are read-modify-written or appended without locks; concurrent sessions can race.
9. **RRSI blind spot.** `rrsi.py prune` only knows rule IDs from `HARNESIUM_ROOT/profiles/`; rules declared in repo manifests are never reported as unused.
10. **Portability.** Docs assume `python3` and POSIX shell; gates run with `shell=True` (cmd.exe on Windows); `shlex.split` is POSIX-only.

## 7. Open questions

- Should a config load error fail closed for `PreToolUse` (deny) while keeping `Stop` fail-open?
- Should `escalate` surface to the human through the runtime (e.g. Claude Code `systemMessage`) rather than only telemetry?
