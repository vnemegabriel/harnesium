#!/usr/bin/env python3
"""Headless fresh-context outer loop driver (agy -p / claude -p / custom) with JSONL ledger.

Round semantics (ratchet):
  * Each round the agent makes ONE falsifiable change in a fresh context.
  * ACCEPT  = agent exited 0 and the oracle passed. The working tree becomes the new
              "last good" snapshot.
  * REJECT  = agent failed/timed out, or the oracle failed/timed out. The working tree is
              restored to the last good snapshot (git-backed, see Snapshotter).
  * Every --holdout-every accepted rounds the holdout command runs; a failing holdout
    escalates (exit 3). Before a successful exit, any accepted rounds not yet covered by a
    holdout check get a final holdout check, so an unchecked result is never reported green.
  * The loop ends on --max-rounds, on --max-rejects consecutive rejects, or when the
    optional --done-cmd passes after an accepted round.

Exit codes: 0 success (>=1 accept, holdouts green) | 1 no accepted round / reject cap |
            2 configuration error | 3 holdout failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_RC = 124  # GNU coreutils `timeout` convention
TAIL_LINES = 30


# --------------------------------------------------------------------------- process helpers


@dataclass
class ProcResult:
    rc: int
    output: str
    timed_out: bool


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill a process and its descendants (a shell=True oracle spawns grandchildren)."""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=30,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_process(cmd, cwd: Path, timeout: int, *, shell: bool = False, stdin_text: str | None = None) -> ProcResult:
    """Run a command with a hard timeout that never raises and never leaves orphans holding pipes.

    subprocess.run(timeout=...) raises TimeoutExpired and, with shell=True, can hang afterwards
    because grandchildren keep stdout open. We isolate the child in its own process group and
    kill the whole tree.
    """
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            cmd,
            shell=shell,
            cwd=str(cwd),
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
    except OSError as exc:  # binary not found, bad cwd, ...
        return ProcResult(127, f"failed to start {cmd!r}: {exc}", False)
    try:
        out, _ = proc.communicate(input=stdin_text, timeout=timeout)
        return ProcResult(proc.returncode, (out or "").strip(), False)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, _ = proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, ValueError, OSError):
            out = ""
        msg = f"[loop] timed out after {timeout}s; process tree killed"
        return ProcResult(TIMEOUT_RC, ((out or "").strip() + "\n" + msg).strip(), True)


def tail(text: str, n: int = TAIL_LINES) -> str:
    return "\n".join(text.splitlines()[-n:])


def run_oracle(cmd: str, cwd: Path, timeout: int) -> ProcResult:
    res = run_process(cmd, cwd, timeout, shell=True)
    return ProcResult(res.rc, tail(res.output), res.timed_out)


def invoke_agent(runtime: str, prompt: str, cwd: Path, timeout: int, agent_cmd: str = "") -> ProcResult:
    if runtime == "custom":
        # Prompt goes on stdin: no argv length limits (Windows caps at ~32k chars).
        return run_process(agent_cmd, cwd, timeout, shell=True, stdin_text=prompt)
    exe = "agy" if runtime == "agy" else "claude"
    return run_process([shutil.which(exe) or exe, "-p", prompt], cwd, timeout)


# --------------------------------------------------------------------------- ledger


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def tail_ledger(path: Path, n: int = 5) -> str:
    if not path.is_file():
        return "(no prior rounds)"
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    return "\n".join(lines[-n:]) if lines else "(no prior rounds)"


def append_ledger(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


# --------------------------------------------------------------------------- snapshots


class SnapshotError(RuntimeError):
    pass


class Snapshotter:
    """Git-backed working-tree snapshots that never touch HEAD, branches, the stash or the real index.

    snapshot(): stage the scope into a throwaway index and `git write-tree` -> tree sha
                (tracked + untracked, .gitignore respected; excluded paths left out).
    restore():  make the scope match a tree: rewrite changed files, delete files the tree lacks.
    Tree objects are kept alive by the ledger only; `git gc` may prune them after its grace period.
    """

    def __init__(self, cwd: Path, exclude: list[Path]):
        top = self._git(["rev-parse", "--show-toplevel"], cwd=cwd).strip()
        if not top:
            raise SnapshotError(f"not inside a git work tree: {cwd}")
        self.top = Path(top).resolve()
        rel = os.path.relpath(cwd.resolve(), self.top).replace(os.sep, "/")
        self.scope = "." if rel == "." else rel
        self.excludes: list[str] = []
        for p in exclude:
            try:
                r = p.resolve().relative_to(self.top).as_posix()
            except ValueError:
                continue  # outside the repo: nothing to exclude
            self.excludes.append(f":(exclude){r}")
        self._tmpdir = Path(tempfile.mkdtemp(prefix="harnesium_loop_"))
        self._index = self._tmpdir / "index"
        real_index = Path(self._git(["rev-parse", "--git-path", "index"]).strip())
        if not real_index.is_absolute():
            real_index = self.top / real_index
        self._seed = real_index if real_index.is_file() else None

    def _git(self, args: list[str], *, cwd: Path | None = None, index: bool = False, stdin: str | None = None) -> str:
        env = os.environ.copy()
        if index:
            env["GIT_INDEX_FILE"] = str(self._index)
        try:
            res = subprocess.run(
                ["git", *args],
                cwd=str(cwd or self.top),
                env=env,
                input=stdin,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SnapshotError(f"git {' '.join(args)}: {exc}") from exc
        if res.returncode != 0:
            raise SnapshotError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
        return res.stdout

    def _pathspec(self) -> list[str]:
        return ["--", self.scope, *self.excludes]

    def snapshot(self) -> str:
        # Seeding from the real index reuses git's stat cache, so unchanged files are not rehashed.
        if self._seed is not None:
            shutil.copyfile(self._seed, self._index)
        elif self._index.exists():
            self._index.unlink()
        self._git(["add", "-A", *self._pathspec()], index=True)
        return self._git(["write-tree"], index=True).strip()

    def restore(self, good: str) -> list[str]:
        """Restore the scope to tree `good`. Returns the paths deleted."""
        current = self.snapshot()
        if current == good:
            return []
        added = self._git(["diff-tree", "-r", "-z", "--name-only", "--diff-filter=A", good, current, *self._pathspec()])
        deleted = [p for p in added.split("\0") if p]
        for rel in deleted:
            target = self.top / rel
            try:
                target.unlink()
            except FileNotFoundError:
                pass
            # prune directories left empty, but never above the scope root
            parent = target.parent
            scope_root = (self.top / self.scope).resolve()
            while parent.resolve() != scope_root and scope_root in parent.resolve().parents:
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
        self._git(["read-tree", good], index=True)
        files = self._git(["ls-files", "-z", *self._pathspec()], index=True)
        if files:
            self._git(["checkout-index", "-f", "-z", "--stdin"], index=True, stdin=files)
        return deleted

    def close(self) -> None:
        shutil.rmtree(self._tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- main loop


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Fresh-context deterministic outer loop with JSONL ledger.")
    ap.add_argument("--runtime", choices=("agy", "claude", "custom"), default="agy")
    ap.add_argument("--agent-cmd", default="", help="Shell command for --runtime custom; the prompt is sent on stdin")
    ap.add_argument("--cwd", default=".")
    ap.add_argument("--spec", required=True, help="Path to flat task/spec file")
    ap.add_argument("--oracle", required=True, help="Deterministic verification shell command (gate for every round)")
    ap.add_argument("--done-cmd", default="", help="Optional shell command; when it passes after an accepted round the loop finishes")
    ap.add_argument("--ledger", default="ledger.jsonl", help="JSONL ledger path (relative to cwd or absolute)")
    ap.add_argument("--max-rounds", type=int, default=6)
    ap.add_argument("--max-rejects", type=int, default=3)
    ap.add_argument("--holdout-cmd", default="", help="Optional holdout command run every K accepted rounds and before success")
    ap.add_argument("--holdout-every", type=int, default=4)
    ap.add_argument(
        "--revert",
        choices=("auto", "git", "none"),
        default="auto",
        help="Undo rejected rounds: git = required (error outside a git work tree), auto = git when available, none = keep changes",
    )
    ap.add_argument("--timeout", type=int, default=600, help="Per-call timeout in seconds (agent, oracle, holdout)")
    ap.add_argument("--dry-run", action="store_true", help="Validate spec, oracle, and ledger without calling an agent")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    cwd = Path(args.cwd).resolve()
    spec_path = Path(args.spec) if Path(args.spec).is_absolute() else cwd / args.spec
    if not spec_path.is_file():
        print(f"error: spec file not found: {spec_path}", file=sys.stderr)
        return 2
    if args.runtime == "custom" and not args.agent_cmd.strip():
        print("error: --runtime custom requires --agent-cmd", file=sys.stderr)
        return 2
    if args.max_rounds < 1 or args.max_rejects < 1 or args.timeout < 1:
        print("error: --max-rounds, --max-rejects and --timeout must be >= 1", file=sys.stderr)
        return 2

    ledger_path = Path(args.ledger) if Path(args.ledger).is_absolute() else cwd / args.ledger
    spec_text = spec_path.read_text(encoding="utf-8", errors="replace")

    if args.dry_run:
        res = run_oracle(args.oracle, cwd, min(args.timeout, 60))
        print(json.dumps({
            "dry_run": True, "cwd": str(cwd), "spec": str(spec_path), "ledger": str(ledger_path),
            "oracle_rc": res.rc, "oracle_timed_out": res.timed_out, "oracle_tail": res.output,
        }, indent=2))
        return 0 if res.rc == 0 else 1

    snap: Snapshotter | None = None
    if args.revert != "none":
        try:
            snap = Snapshotter(cwd, exclude=[ledger_path])
        except SnapshotError as exc:
            if args.revert == "git":
                print(f"error: --revert git: {exc}", file=sys.stderr)
                return 2
            print(f"[loop] warning: rejected rounds will NOT be reverted ({exc})", file=sys.stderr)

    try:
        return _run_rounds(args, cwd, spec_path, spec_text, ledger_path, snap)
    except SnapshotError as exc:
        append_ledger(ledger_path, {"ts": now_iso(), "runtime": args.runtime, "hypothesis": "snapshot-error",
                                    "error": str(exc), "verdict": "ESCALATE"})
        print(f"[loop] snapshot failure; escalating to human: {exc}", file=sys.stderr)
        return 1
    finally:
        if snap is not None:
            snap.close()


def _run_rounds(args, cwd: Path, spec_path: Path, spec_text: str, ledger_path: Path, snap: Snapshotter | None) -> int:
    good_tree = snap.snapshot() if snap else None
    holdout_tree = good_tree  # last tree that passed a holdout (baseline is trusted by definition)
    consecutive_rejects = 0
    accepted_count = 0
    unchecked_accepts = 0  # accepted rounds not yet covered by a holdout run
    last_oracle_tail = ""
    revert_note = (
        "If the oracle fails, your change is reverted automatically."
        if snap else "Rejected changes are NOT reverted; keep changes small and self-contained."
    )

    def holdout(rnd: int, reason: str) -> bool:
        nonlocal unchecked_accepts, holdout_tree
        h = run_oracle(args.holdout_cmd, cwd, args.timeout)
        ok = h.rc == 0
        append_ledger(ledger_path, {
            "ts": now_iso(), "round": rnd, "runtime": args.runtime, "hypothesis": f"holdout-check ({reason})",
            "oracle_cmd": args.holdout_cmd, "oracle_rc": h.rc, "oracle_timed_out": h.timed_out,
            "verdict": "ACCEPT" if ok else "ESCALATE", "tree": good_tree,
            **({} if ok else {"last_holdout_green_tree": holdout_tree}),
        })
        if ok:
            unchecked_accepts = 0
            holdout_tree = good_tree
            print(f"[loop] holdout passed ({reason})")
        else:
            hint = (f"\n[loop] last holdout-green tree: {holdout_tree} "
                    f"(restore with: git restore --source={holdout_tree} --worktree -- .)") if holdout_tree else ""
            print(f"[loop] holdout failed (rc={h.rc}); escalating.\n{h.output}{hint}", file=sys.stderr)
        return ok

    def finish(rnd: int, reason: str) -> int:
        if accepted_count == 0:
            return 1
        if args.holdout_cmd and unchecked_accepts > 0 and not holdout(rnd, f"final, {reason}"):
            return 3
        return 0

    rnd = 0
    for rnd in range(1, args.max_rounds + 1):
        prompt = (
            f"Round {rnd}/{args.max_rounds} (fresh context).\n"
            f"Task spec ({spec_path.name}):\n{spec_text}\n\n"
            f"Recent ledger:\n{tail_ledger(ledger_path)}\n\n"
            f"Latest oracle output:\n{last_oracle_tail or '(initial run)'}\n\n"
            "Make ONE minimal, falsifiable change toward the spec. The change is kept only if the oracle "
            f"`{args.oracle}` passes afterwards. {revert_note} Do not alter unrelated files."
        )
        agent = invoke_agent(args.runtime, prompt, cwd, args.timeout, args.agent_cmd)
        oracle: ProcResult | None = None
        if agent.rc == 0:
            oracle = run_oracle(args.oracle, cwd, args.timeout)
            last_oracle_tail = oracle.output
        else:
            # Skip the oracle: a failed/timed-out agent is a reject regardless of the tree state.
            last_oracle_tail = f"(oracle not run: agent rc={agent.rc})\n{tail(agent.output, 10)}"

        accepted = oracle is not None and oracle.rc == 0
        verdict = "ACCEPT" if accepted else "REJECT"
        reverted: list[str] | None = None
        tree = None
        if accepted:
            if snap:
                good_tree = tree = snap.snapshot()
        elif snap and good_tree:
            reverted = snap.restore(good_tree)
            tree = good_tree

        row = {
            "ts": now_iso(), "round": rnd, "runtime": args.runtime,
            "hypothesis": f"round-{rnd} against {spec_path.name}",
            "agent_rc": agent.rc, "agent_timed_out": agent.timed_out,
            "oracle_cmd": args.oracle,
            "oracle_rc": oracle.rc if oracle else None, "oracle_timed_out": bool(oracle and oracle.timed_out),
            "verdict": verdict, "reverted": reverted is not None, "tree": tree,
        }
        append_ledger(ledger_path, row)
        print(f"[loop] round={rnd} verdict={verdict} agent_rc={agent.rc} oracle_rc={row['oracle_rc']}"
              + (" (timeout)" if agent.timed_out or row["oracle_timed_out"] else "")
              + (" reverted" if reverted is not None else ""))

        if accepted:
            accepted_count += 1
            unchecked_accepts += 1
            consecutive_rejects = 0
            if args.holdout_cmd and accepted_count % max(1, args.holdout_every) == 0:
                if not holdout(rnd, f"every {args.holdout_every} accepts"):
                    return 3
            if args.done_cmd:
                d = run_oracle(args.done_cmd, cwd, args.timeout)
                if d.rc == 0:
                    print(f"[loop] done-cmd passed after round {rnd}")
                    return finish(rnd, "done")
            continue

        consecutive_rejects += 1
        if consecutive_rejects >= args.max_rejects:
            append_ledger(ledger_path, {
                "ts": now_iso(), "round": rnd, "runtime": args.runtime, "hypothesis": "reject-cap-reached",
                "oracle_cmd": args.oracle, "oracle_rc": row["oracle_rc"], "verdict": "ESCALATE", "tree": good_tree,
            })
            print(f"[loop] max_rejects ({args.max_rejects}) reached; escalating to human.", file=sys.stderr)
            rc = finish(rnd, "reject cap")
            return 1 if rc == 0 else rc

    return finish(rnd, "max rounds")


if __name__ == "__main__":
    sys.exit(main())
