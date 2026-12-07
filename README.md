# Harnesium — Deterministic Agent Harness for Engineering Workflows

**Why Harnesium exists:** Prompt-based rules in `GEMINI.md`, `CLAUDE.md`, or `AGENTS.md` are soft instructions: they decay over long sessions, fail to stop premature "I'm done" exits, and drift when you switch between agent runtimes. Harnesium moves deterministic safety invariants, IP clean-room filters, and fast verification gates out of LLM memory into a tiny, zero-dependency Python 3 stdlib hook engine shared by **Google Antigravity** and **Claude Code**, while isolating multi-round or heavy compute jobs inside fresh-context orchestrators.

**How the pieces fit together:**
1. **Dual-Runtime Adapter (`bin/hook.py`):** One CLI entrypoint wired into both Antigravity (`~/.gemini/config/hooks.json`) and Claude Code (`~/.claude/settings.json`). Auto-detects each runtime's wire schema, normalizes tool calls, and enforces fail-loud decisions (`allow`, `deny`, `force_ask`, `continue`) with zero silent argument rewriting.
2. **Pre-Project Domain Profiles (`profiles/*.json`):** Reusable Day-0 engineering presets (`base`, `openfoam`, `markdown-docs`, `latex`, `clean-room`, `hpc-ssh`). Any repo opts in with one small `.agents/harness.json` — or maps externally via gitignored `local_repos.json` when you prefer not to commit harness files into a shared/team repository.
3. **Hybrid Loop Model:**
   - **Inner loop (`Stop` hook, `<= 60s`):** SHA1 hash-gated (`last_green`) and changed-file glob-scoped. Unchanged turns exit in `< 100 ms`; failing checks block premature stop up to 2 auto-fix retries before escalating the exact failure output back to the human.
   - **Outer loop (`workflows/*.py` & `bin/loop.py`):** Fresh-context multi-round execution (implementer -> critic -> deterministic oracle) backed by a flat append-only `ledger.jsonl` so long tasks never suffer context rot.
4. **RRSI Telemetry (`events.jsonl` + `bin/rrsi.py`):** *Regularized Rule Self-Improvement* — logs every block, confirmation prompt, and gate outcome so you can prune dead rules that never prevent real failures.

---

## 5-Minute Quickstart

### 1. Clone and Run Self-Tests

```bash
git clone https://github.com/vnemegabriel/harnesium.git
cd harnesium
export HARNESIUM_ROOT="$(pwd)"
python3 -m unittest discover -s tests -v
```

### 2. Wire Your Agent Runtime(s)

Replace `<HARNESIUM_ROOT>` with the absolute path to your cloned directory (for example, `~/src/harnesium`).

**Google Antigravity (`~/.gemini/config/hooks.json`):**

```json
{
  "harnesium": {
    "SessionStart": [
      {
        "type": "command",
        "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event SessionStart",
        "timeout": 10
      }
    ],
    "PreToolUse": [
      {
        "matcher": "run_command|write_file|edit_file",
        "hooks": [
          {
            "type": "command",
            "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event PreToolUse",
            "timeout": 10
          }
        ]
      }
    ],
    "Stop": [
      {
        "type": "command",
        "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event Stop",
        "timeout": 65
      }
    ]
  }
}
```

**Claude Code (`~/.claude/settings.json` — merge under the top-level `"hooks"` key):**

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event SessionStart",
            "timeout": 10
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit",
        "hooks": [
          {
            "type": "command",
            "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event PreToolUse",
            "timeout": 10
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 <HARNESIUM_ROOT>/bin/hook.py --event Stop",
            "timeout": 65
          }
        ]
      }
    ]
  }
}
```

### 3. Attach a Project Manifest

Copy one of the starter manifests from `examples/` into your project as `.agents/harness.json`, or copy `local_repos.example.json` to `local_repos.json` (gitignored) to configure external/shared repositories without touching their git history.

```bash
mkdir -p /path/to/your-project/.agents
cp examples/cfd-openfoam.harness.json /path/to/your-project/.agents/harness.json
```

---

## Pre-Project Domain Profiles

| Profile | Focus | Key Deterministic Guards & Fast Checks |
| :------ | :---- | :------------------------------------- |
| `base` | Universal safety (always active) | Blocks `sudo`, `git push`, `--no-verify`, destructive root `rm`; prompts on `git reset --hard` / `clean -f`. |
| `openfoam` | CFD & numerical simulation | Blocks staging `polyMesh`, `processor*`, `postProcessing/`, `log.*`; flags `awk` without `LC_ALL=C`, stray `*/` in OpenFOAM banners, and `FOAM FATAL` logs. |
| `markdown-docs` | Technical documentation | Verifies every relative Markdown link resolves on disk when `**/*.md` files change. |
| `latex` | Papers, theses & manuals | Flags unverified `[F]` evidence tags inside edited `**/*.tex` files; pairs with repo `make` gates. |
| `clean-room` | IP-sensitive & regulated work | Blocks writes matching configured `clean_room_deny_regex` terms or paths, across Write, Edit, MultiEdit, NotebookEdit, and visible shell writes. |
| `hpc-ssh` | Remote cluster / HPC runs | Blocks deleting `runs-*` or mutating active sweep scripts over SSH; prompts on non-read-only SSH to configured `hpc_hosts`. |

### Threat model: what the guards are and are not

The guards catch mistakes. They are not a security boundary.

`deny_shell`, `force_ask_shell`, `read_only`, and `clean_room_deny_regex` are regex and static-parse checks over the text of a tool call. They stop an agent that is working honestly from doing the wrong thing by accident: pushing, writing into generated output, pasting a vendor term into a file. They do not stop an agent, or a prompt injection, that is trying to get around them. For example, `G=git; $G push` passes the `base.no-git-push` rule, because the regex never sees `git push`.

`read_only` and clean-room apply to every write tool (`Write`, `Edit`, `MultiEdit`, `NotebookEdit`, Antigravity `write_file`/`edit_file`) and to shell commands whose write targets are visible in the text: redirects (`>`, `>>`, `2>`, `&>`), `tee`, `sed -i`/`perl -i`, `cp`/`mv`/`install`/`ln`/`rsync`, `rm`/`touch`/`truncate`/`mkdir`, and `dd of=`. Relative shell paths resolve against the repository root. The parser does not see through:

- variables, `eval`, command substitution, or aliases (`T=build/generated; echo x > $T/out`);
- a `cd` earlier in the same command;
- interpreters that write files themselves (`python -c`, `node -e`, PowerShell `Set-Content`/`Out-File`);
- scripts or Makefiles that the command runs.

If you need a real boundary, enforce it below the agent: OS file permissions or a read-only mount for protected paths, a container or VM without network credentials for pushes, and branch protection on the remote.

---

## Repository Map

- `docs/architecture-guide.html` — Standalone interactive architecture diagram, dual-runtime wire simulator, and manifest builder (open directly in any browser).
- `bin/hook.py` — Unified lifecycle hook entrypoint (`SessionStart`, `PreToolUse`, `Stop`).
- `bin/loop.py` — Headless fresh-context outer loop driver (`agy -p` / `claude -p`) writing `ledger.jsonl`.
- `bin/rrsi.py` — Telemetry summary and dead-rule pruning report (`python3 bin/rrsi.py summary | prune | tail`).
- `engine/` — Pure Python 3 stdlib modules (`config.py`, `guard.py`, `gates.py`, `checks.py`, `session.py`, `telemetry.py`).
- `profiles/` — Pre-project declarative profiles (`base`, `openfoam`, `markdown-docs`, `latex`, `clean-room`, `hpc-ssh`).
- `examples/` — Minimal starter `.agents/harness.json` manifests for CFD, LaTeX, and IP clean-room projects.
- `workflows/` — Antigravity `run_workflow` templates (`implement_critic_gate.py`, `parallel_audit.py`).
- `local_repos.example.json` — Template for gitignored `local_repos.json` local path overrides.
- `tests/test_harness.py` — End-to-end unit tests for both Antigravity and Claude Code wire payloads.

## Verification & RRSI Commands

```bash
python3 -m unittest discover -s tests -v
python3 bin/rrsi.py summary
python3 bin/rrsi.py prune
python3 bin/loop.py --dry-run --spec README.md --oracle "echo ok"
```

## License

[MIT](LICENSE)
