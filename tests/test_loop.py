"""Tests for bin/loop.py: holdout cadence, revert of rejected rounds, timeout handling."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HARNESIUM_ROOT = Path(__file__).resolve().parent.parent
LOOP_BIN = HARNESIUM_ROOT / "bin" / "loop.py"

# Fake agent: executes plan[i] on its i-th call. Its counter lives outside the repo so reverts never reset it.
FAKE_AGENT = textwrap.dedent(
    """
    import json, os, sys, time
    from pathlib import Path
    state = Path(sys.argv[1])
    sys.stdin.read()  # the prompt
    plan = json.loads((state / "plan.json").read_text())
    n_file = state / "calls"
    n = int(n_file.read_text()) if n_file.exists() else 0
    n_file.write_text(str(n + 1))
    step = plan[n] if n < len(plan) else {}
    for rel, content in step.get("write", {}).items():
        p = Path(rel); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(content)
    for rel in step.get("delete", []):
        os.remove(rel)
    time.sleep(step.get("sleep", 0))
    sys.exit(step.get("rc", 0))
    """
)

# Oracle: fails if value.txt contains BAD; mode "hang" spawns a grandchild and blocks (tests tree kill).
FAKE_ORACLE = textwrap.dedent(
    """
    import subprocess, sys
    from pathlib import Path
    if Path("hang.flag").exists():
        subprocess.run([sys.executable, "-c", "import time; time.sleep(60)"])
    v = Path("value.txt")
    sys.exit(1 if v.exists() and "BAD" in v.read_text() else 0)
    """
)


def q(path: Path | str) -> str:
    return f'"{path}"'


class TestLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="harnesium_loop_test_"))
        self.state = self.tmp / "state"
        self.state.mkdir()
        (self.state / "agent.py").write_text(FAKE_AGENT, encoding="utf-8")
        (self.state / "oracle.py").write_text(FAKE_ORACLE, encoding="utf-8")
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self._git("init", "-q")
        self._git("config", "user.email", "test@local")
        self._git("config", "user.name", "Test")
        (self.repo / "SPEC.md").write_text("Make value.txt good.\n", encoding="utf-8")
        (self.repo / "README.md").write_text("tracked\n", encoding="utf-8")
        (self.repo / "value.txt").write_text("0\n", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "init")
        self.agent_cmd = f"{q(sys.executable)} {q(self.state / 'agent.py')} {q(self.state)}"
        self.oracle_cmd = f"{q(sys.executable)} {q(self.state / 'oracle.py')}"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def run_loop(self, plan: list[dict], *extra: str, cwd: Path | None = None, timeout: int = 60):
        (self.state / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
        cmd = [
            sys.executable, str(LOOP_BIN), "--runtime", "custom", "--agent-cmd", self.agent_cmd,
            "--cwd", str(cwd or self.repo), "--spec", "SPEC.md", "--oracle", self.oracle_cmd,
            "--max-rounds", str(len(plan)), *extra,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res, self.ledger(cwd or self.repo)

    def ledger(self, cwd: Path) -> list[dict]:
        p = cwd / "ledger.jsonl"
        if not p.exists():
            return []
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]

    @staticmethod
    def rounds(rows: list[dict]) -> list[dict]:
        return [r for r in rows if str(r.get("hypothesis", "")).startswith("round-")]

    @staticmethod
    def holdouts(rows: list[dict]) -> list[dict]:
        return [r for r in rows if str(r.get("hypothesis", "")).startswith("holdout-check")]

    # ------------------------------------------------------------------ holdout cadence

    def test_loop_continues_after_accept_and_runs_holdout_every_k(self) -> None:
        plan = [{"write": {"value.txt": str(i)}} for i in range(4)]
        res, rows = self.run_loop(plan, "--holdout-cmd", self.oracle_cmd, "--holdout-every", "2")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([r["verdict"] for r in self.rounds(rows)], ["ACCEPT"] * 4)
        hs = self.holdouts(rows)
        self.assertEqual([h["round"] for h in hs], [2, 4])
        self.assertTrue(all(h["verdict"] == "ACCEPT" for h in hs))

    def test_holdout_failure_escalates_with_exit_3(self) -> None:
        plan = [{"write": {"value.txt": "1"}}, {"write": {"value.txt": "2"}}, {"write": {"value.txt": "3"}}]
        failing = f'{q(sys.executable)} -c "import sys; sys.exit(5)"'
        res, rows = self.run_loop(plan, "--holdout-cmd", failing, "--holdout-every", "2")
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertEqual(len(self.rounds(rows)), 2, "loop must stop at the failing holdout")
        h = self.holdouts(rows)[-1]
        self.assertEqual((h["verdict"], h["oracle_rc"]), ("ESCALATE", 5))
        self.assertTrue(h["last_holdout_green_tree"])

    def test_final_holdout_covers_unchecked_accepts(self) -> None:
        res, rows = self.run_loop([{"write": {"value.txt": "1"}}], "--holdout-cmd", self.oracle_cmd, "--holdout-every", "4")
        self.assertEqual(res.returncode, 0, res.stderr)
        hs = self.holdouts(rows)
        self.assertEqual(len(hs), 1)
        self.assertIn("final", hs[0]["hypothesis"])

    def test_done_cmd_stops_early(self) -> None:
        plan = [{"write": {"value.txt": "1"}}, {"write": {"value.txt": "2"}}, {"write": {"value.txt": "3"}}]
        done = f'{q(sys.executable)} -c "import sys; sys.exit(0 if open(\'value.txt\').read()==\'2\' else 1)"'
        res, rows = self.run_loop(plan, "--done-cmd", done)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.rounds(rows)), 2)

    # ------------------------------------------------------------------ revert

    def test_rejected_round_is_reverted_to_last_accepted_state(self) -> None:
        head = self._git("rev-parse", "HEAD").strip()
        status_before = self._git("status", "--porcelain")
        plan = [
            {"write": {"value.txt": "1", "kept/new.txt": "keep"}},
            {"write": {"value.txt": "BAD", "stray/deep/x.txt": "junk"}, "delete": ["README.md"]},
        ]
        res, rows = self.run_loop(plan, "--max-rejects", "5")
        self.assertEqual(res.returncode, 0, res.stderr)
        r1, r2 = self.rounds(rows)
        self.assertEqual((r1["verdict"], r2["verdict"]), ("ACCEPT", "REJECT"))
        self.assertTrue(r2["reverted"])
        self.assertEqual((self.repo / "value.txt").read_text(), "1")
        self.assertEqual((self.repo / "kept" / "new.txt").read_text(), "keep")
        self.assertEqual((self.repo / "README.md").read_text(), "tracked\n")
        self.assertFalse((self.repo / "stray").exists(), "untracked files and emptied dirs must be removed")
        # The user's git state is untouched: same HEAD, nothing staged, no stash.
        self.assertEqual(self._git("rev-parse", "HEAD").strip(), head)
        self.assertEqual(self._git("diff", "--cached", "--name-only"), "")
        self.assertEqual(self._git("stash", "list"), "")
        self.assertEqual(status_before, "")
        # The ledger itself survives reverts.
        self.assertEqual(len(rows), 2)

    def test_revert_to_baseline_and_reject_cap(self) -> None:
        plan = [{"write": {"value.txt": "BAD"}}, {"write": {"value.txt": "BAD"}, "rc": 1}]
        res, rows = self.run_loop(plan, "--max-rejects", "2")
        self.assertEqual(res.returncode, 1)
        self.assertEqual((self.repo / "value.txt").read_text(), "0\n")
        self.assertEqual(rows[-1]["hypothesis"], "reject-cap-reached")
        self.assertIsNone(self.rounds(rows)[1]["oracle_rc"], "oracle is not run when the agent fails")

    def test_revert_is_scoped_to_cwd_subdirectory(self) -> None:
        sub = self.repo / "sub"
        sub.mkdir()
        (sub / "SPEC.md").write_text("x", encoding="utf-8")
        (sub / "value.txt").write_text("0", encoding="utf-8")
        self._git("add", "-A")
        self._git("commit", "-q", "-m", "sub")
        (self.repo / "outside.txt").write_text("user edit", encoding="utf-8")  # concurrent edit outside scope
        res, rows = self.run_loop([{"write": {"value.txt": "BAD", "new.txt": "x"}}], cwd=sub)
        self.assertTrue(self.rounds(rows)[0]["reverted"], res.stderr)
        self.assertEqual((sub / "value.txt").read_text(), "0")
        self.assertFalse((sub / "new.txt").exists())
        self.assertEqual((self.repo / "outside.txt").read_text(), "user edit")

    def test_revert_git_outside_repo_is_config_error(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        (plain / "SPEC.md").write_text("x", encoding="utf-8")
        res, _ = self.run_loop([{}], "--revert", "git", cwd=plain)
        self.assertEqual(res.returncode, 2)
        res, rows = self.run_loop([{"write": {"value.txt": "BAD"}}], cwd=plain)  # auto: warn and continue
        self.assertIn("NOT be reverted", res.stderr)
        self.assertFalse(rows[0]["reverted"])
        self.assertEqual((plain / "value.txt").read_text(), "BAD")

    # ------------------------------------------------------------------ timeouts

    def test_oracle_timeout_is_a_reject_not_a_crash(self) -> None:
        (self.repo / ".git" / "info" / "exclude").write_text("hang.flag\n", encoding="utf-8")
        (self.repo / "hang.flag").write_text("", encoding="utf-8")
        start = time.monotonic()
        res, rows = self.run_loop([{"write": {"value.txt": "1"}}], "--timeout", "2", timeout=40)
        self.assertLess(time.monotonic() - start, 30, "grandchild must be killed, not waited on")
        self.assertEqual(res.returncode, 1, res.stderr)
        r = self.rounds(rows)[0]
        self.assertEqual((r["verdict"], r["oracle_timed_out"], r["oracle_rc"]), ("REJECT", True, 124))
        self.assertTrue(r["reverted"])
        self.assertEqual((self.repo / "value.txt").read_text(), "0\n")

    def test_agent_timeout_is_a_reject_and_reverted(self) -> None:
        res, rows = self.run_loop([{"write": {"value.txt": "half"}, "sleep": 30}], "--timeout", "2", timeout=40)
        self.assertEqual(res.returncode, 1, res.stderr)
        r = self.rounds(rows)[0]
        self.assertEqual((r["verdict"], r["agent_timed_out"]), ("REJECT", True))
        self.assertEqual((self.repo / "value.txt").read_text(), "0\n")

    def test_dry_run_reports_oracle_timeout(self) -> None:
        cmd = [sys.executable, str(LOOP_BIN), "--dry-run", "--cwd", str(self.repo), "--spec", "SPEC.md",
               "--oracle", f'{q(sys.executable)} -c "import time; time.sleep(30)"', "--timeout", "1"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 1)
        self.assertTrue(json.loads(res.stdout)["oracle_timed_out"])


if __name__ == "__main__":
    unittest.main()
