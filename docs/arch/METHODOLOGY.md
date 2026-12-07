# Architecture Record Methodology

This is how Harnesium keeps track of its architecture, its changes, and the
decisions behind them. It is executed by the `archivist` subagent
(`.claude/agents/archivist.md`, invoked with `/arch-sync`) and enforced
mechanically by `tools/archcheck.py`. Humans follow the same rules.

The principle is the same one Harnesium applies to agents: prose rules decay,
so the record is **versioned with the code**, **reconciled at fixed trigger
points**, and **checked by a deterministic script**, not by memory.

## 1. The three layers

| Layer | Question it answers | File | Write mode |
|---|---|---|---|
| State | What is the system *now*? | `ARCHITECTURE.md` | Rewrite in place to match `HEAD` |
| Change | What changed, and when? | `CHANGELOG.md` | Append-only under `Unreleased` |
| Decision | Why is it this way, and what did we give up? | `decisions/NNNN-*.md` | Immutable once Accepted; supersede |

A fourth file, `state.json`, is the archivist's cursor: the last `main` commit
whose effects are reflected in the record. It makes each run incremental.

## 2. When the record is updated (triggers)

1. **After every merge to `main`.** Run `/arch-sync`. Preferred: as a follow-up
   commit in the same PR before merge, so the record lands with the code.
2. **Before tagging a release.** Move `Unreleased` entries under the version heading.
3. **When a PR changes a contract** (see rubric). The PR is not ready until its
   CHANGELOG line and, if triggered, its ADR exist.
4. **On demand**, when someone asks why something is built a certain way and the
   answer is not in an ADR. The answer becomes a retroactive ADR.

## 3. Impact rubric (classify every change)

| Class | Definition in Harnesium terms | Record |
|---|---|---|
| `contract` | Changes something an outside party depends on: hook stdin/stdout/exit-code wire format for either runtime; `harness.json` / profile / `local_repos.json` schema or merge semantics; decision vocabulary (`allow`/`deny`/`force_ask`/`continue`/`escalate`); file formats of `events.jsonl`, `ledger.jsonl`, `state/`; CLI flags of `bin/*.py`. | CHANGELOG (**Breaking** if not backward compatible) + ADR if triggered + ARCHITECTURE |
| `behavior` | Same contracts, different outcome: a guard now blocks/allows something new, a gate runs differently, a default changes. | CHANGELOG + ARCHITECTURE if an invariant or gap moved |
| `internal` | Refactor, performance, new tests, no observable change. | Nothing, unless module layout changed (then ARCHITECTURE) |
| `docs/chore` | Docs, CI config, formatting. | Nothing (CI changes affecting gates: `behavior`) |

## 4. ADR triggers (write one when any is true)

- A new or changed **contract** (above).
- A **safety or security posture** change: fail-open vs fail-closed, what is
  guarded, what bypasses a guard.
- A new **dependency** (anything beyond the Python stdlib) or a new supported runtime.
- A choice between **two or more credible alternatives** that a future
  contributor could reasonably reverse without knowing why.
- Something **hard to undo**: on-disk formats, public names, profile IDs (RRSI keys on them).

Do **not** write ADRs for: refactors, renames inside a module, test additions,
bug fixes that restore documented behavior.

## 5. ADR format

Copy `decisions/0000-template.md`. Rules:

- Number sequentially, never reuse. Filename `NNNN-kebab-title.md`.
- Status is one of `Proposed`, `Accepted`, `Accepted (retroactive)`, `Deprecated`,
  `Superseded by NNNN`. Retroactive means the decision predates the record and was
  reconstructed from code; it carries less authority and should be revisited.
- **Consequences must include negatives.** List what the decision costs or
  leaves unguarded, with evidence.
- Accepted ADRs are immutable except for the Status line. To change a decision,
  write a new ADR with `Supersedes: NNNN`.
- Add a row to `decisions/README.md` in the same commit.

## 6. CHANGELOG format

[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) sections
(`Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`) under
`## [Unreleased]`. One line per change, ending with the ref:
`- Stop gate now notifies the human on escalate. (#12, ADR-0009)`.
Prefix breaking contract changes with `**Breaking:**`.

## 7. ARCHITECTURE.md rules

- Describes `HEAD` only. No "previously", no "we used to".
- Every module listed in the module map must exist, and every Python module under
  `engine/`, `bin/`, `workflows/` must be listed (checked by `archcheck.py`).
- Invariants are stated as testable sentences and, where a test exists, cite it.
- "Known gaps" is the honest list of what the design does not yet guarantee.
  A gap is removed only when the fixing commit is cited in the CHANGELOG.

## 8. Mechanical checks (`tools/archcheck.py`)

Stdlib-only, exit code 1 on any finding:

1. Every `*.py` under `engine/`, `bin/`, `workflows/` appears in ARCHITECTURE.md.
2. Every path in ARCHITECTURE.md's module map exists.
3. ADR files are numbered contiguously, have Status/Date/Context/Decision/Consequences,
   use a valid status, and each `Superseded by NNNN` / `Supersedes: NNNN` points at an existing ADR.
4. `decisions/README.md` lists every ADR exactly once.
5. `CHANGELOG.md` has an `## [Unreleased]` section.
6. `state.json` has a 40-hex `last_reviewed_sha` (and, inside a git checkout,
   that commit exists).

Run it locally with `python3 tools/archcheck.py`. It is safe to add to CI.

## 9. Known limits of this methodology

- It depends on someone running `/arch-sync`. Without a CI check or a scheduled
  run, the record drifts silently between runs. `archcheck.py` only catches
  structural drift (missing modules, broken ADR links), not semantic drift
  (ARCHITECTURE.md describing behavior that changed).
- Retroactive ADRs are reconstructions. They record what the code does and the
  most plausible rationale, not the author's actual reasoning.
