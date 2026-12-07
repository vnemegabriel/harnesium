"""Write-guard coverage: read_only and clean-room must hold for every tool that writes.

Each test pins one bypass that existed when the guard only inspected Write/Edit fields.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESIUM_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESIUM_ROOT))

from engine.guard import evaluate_pre_tool, shell_write_targets  # noqa: E402


class TestWriteGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="harnesium_guard_"))
        self.cfg = {
            "repo_root": str(self.root),
            "repo_name": "guard_repo",
            "read_only": ["build/generated/"],
            "clean_room_enabled": True,
            "clean_room_deny_regex": [r"\bPROPRIETARY_VENDOR\b"],
            "deny_shell": [],
            "force_ask_shell": [],
        }
        self.ro_file = str(self.root / "build" / "generated" / "out.csv")

    def decide(self, action: str, args: dict) -> tuple[str, str]:
        decision, rule_id, _ = evaluate_pre_tool(action, args, self.cfg)
        return decision, rule_id

    # --- MultiEdit -----------------------------------------------------------
    def test_multiedit_clean_room(self) -> None:
        args = {
            "file_path": str(self.root / "notes.md"),
            "edits": [
                {"old_string": "a", "new_string": "harmless"},
                {"old_string": "b", "new_string": "from PROPRIETARY_VENDOR source"},
            ],
        }
        self.assertEqual(self.decide("write", args), ("deny", "clean-room.ip-boundary"))

    def test_multiedit_read_only(self) -> None:
        args = {"file_path": self.ro_file, "edits": [{"old_string": "a", "new_string": "b"}]}
        self.assertEqual(self.decide("write", args), ("deny", "repo.read_only"))

    # --- NotebookEdit --------------------------------------------------------
    def test_notebookedit_clean_room(self) -> None:
        args = {
            "notebook_path": str(self.root / "analysis.ipynb"),
            "cell_id": "c1",
            "new_source": "# ported from PROPRIETARY_VENDOR\nx = 1",
        }
        self.assertEqual(self.decide("write", args), ("deny", "clean-room.ip-boundary"))

    def test_notebookedit_read_only(self) -> None:
        args = {"notebook_path": str(self.root / "build" / "generated" / "nb.ipynb"), "new_source": "x"}
        self.assertEqual(self.decide("write", args), ("deny", "repo.read_only"))

    # --- Shell writes to protected paths ------------------------------------
    def test_shell_redirect(self) -> None:
        for cmd in (
            "echo x > build/generated/out.csv",
            "echo x >> build/generated/out.csv",
            "make 2> build/generated/err.log",
            "python run.py &> build/generated/log.txt",
            f"echo x >{self.ro_file}",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "repo.read_only"))

    def test_shell_tee(self) -> None:
        cmd = "cat data.csv | tee -a build/generated/out.csv"
        self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "repo.read_only"))

    def test_shell_sed_in_place(self) -> None:
        for cmd in (
            "sed -i 's/a/b/' build/generated/out.csv",
            "sed -i.bak -e 's/a/b/' build/generated/out.csv",
            "sed --in-place 's/a/b/' build/generated/out.csv",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "repo.read_only"))

    def test_shell_cp(self) -> None:
        for cmd in (
            "cp new.csv build/generated/out.csv",
            "cp -r results/ build/generated/",
            "cp -t build/generated/ a.csv b.csv",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "repo.read_only"))

    def test_shell_mv_into_and_out_of(self) -> None:
        for cmd in ("mv new.csv build/generated/out.csv", "mv build/generated/out.csv /tmp/x.csv"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "repo.read_only"))

    def test_shell_write_clean_room_term(self) -> None:
        cmd = "echo 'copied from PROPRIETARY_VENDOR' > notes.md"
        self.assertEqual(self.decide("shell", {"command": cmd}), ("deny", "clean-room.ip-boundary"))

    # --- No false positives on reads / unprotected writes -------------------
    def test_shell_reads_and_safe_writes_allowed(self) -> None:
        for cmd in (
            "cat build/generated/out.csv",
            "cp build/generated/out.csv /tmp/copy.csv",
            "sed 's/a/b/' build/generated/out.csv > /tmp/new.csv",
            "grep x build/generated/out.csv 2>/dev/null",
            "make 2>&1 | tee build.log",
            "git commit -m 'note: a > build/generated/x'",
            "grep PROPRIETARY_VENDOR -r src/",
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.decide("shell", {"command": cmd})[0], "allow")

    def test_shell_write_targets_parser(self) -> None:
        self.assertEqual(shell_write_targets("FOO=1 cp a b && echo > c; dd if=x of=d"), ["b", "c", "d"])

    # --- Documented limit: the regex blocklist is not a security boundary ---
    def test_blocklist_is_not_a_boundary(self) -> None:
        """Pins the limit stated in README 'Threat model'. If this starts failing, update the docs."""
        cfg = dict(self.cfg, deny_shell=json.loads((HARNESIUM_ROOT / "profiles" / "base.json").read_text())["deny_shell"])
        self.assertEqual(evaluate_pre_tool("shell", {"command": "git push origin main"}, cfg)[0], "deny")
        self.assertEqual(evaluate_pre_tool("shell", {"command": "G=git; $G push origin main"}, cfg)[0], "allow")


class TestWriteGuardEndToEnd(unittest.TestCase):
    """MultiEdit through bin/hook.py on the Claude Code runtime (exit code 2 = deny)."""

    def test_claude_multiedit_denied(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="harnesium_guard_e2e_"))
        state = tmp / "state_root"
        state.mkdir()
        (state / "profiles").mkdir()
        for p in (HARNESIUM_ROOT / "profiles").glob("*.json"):
            (state / "profiles" / p.name).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        (state / "local_repos.json").write_text("{}", encoding="utf-8")
        repo = tmp / "repo"
        (repo / ".agents").mkdir(parents=True)
        (repo / ".agents" / "harness.json").write_text(
            json.dumps({"profiles": ["base", "clean-room"], "clean_room_deny_regex": ["SECRET_IP"]}),
            encoding="utf-8",
        )
        env = dict(os.environ, HARNESIUM_ROOT=str(state))
        payload = {
            "hook_event_name": "PreToolUse",
            "cwd": str(repo),
            "tool_name": "MultiEdit",
            "tool_input": {"file_path": str(repo / "a.py"), "edits": [{"old_string": "x", "new_string": "SECRET_IP"}]},
        }
        r = subprocess.run(
            [sys.executable, str(HARNESIUM_ROOT / "bin" / "hook.py")],
            input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("clean-room", r.stderr)


if __name__ == "__main__":
    unittest.main()
