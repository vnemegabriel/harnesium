"""Stop retry-cap escalation must reach the human with the full failure output on both runtimes."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESIUM_ROOT = Path(__file__).resolve().parent.parent
HOOK_BIN = HARNESIUM_ROOT / "bin" / "hook.py"

GATE_LINES = 300  # above both the 25-line retry tail and the 200-line inline escalation cap
CONTINUE_TAIL = 25
ESCALATE_INLINE = 200


def run_hook(payload: dict, env: dict[str, str]) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env.update(env)
    return subprocess.run(
        [sys.executable, str(HOOK_BIN)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=full_env,
        timeout=30,
    )


class TestStopEscalation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="harnesium_esc_"))
        self.root = self.tmp / "root"
        self.root.mkdir()
        shutil.copytree(HARNESIUM_ROOT / "profiles", self.root / "profiles")
        (self.root / "local_repos.json").write_text("{}", encoding="utf-8")
        self.env = {"HARNESIUM_ROOT": str(self.root)}

        gate_script = self.tmp / "failing_gate.py"
        gate_script.write_text(
            "import sys\n"
            f"for i in range({GATE_LINES}):\n"
            "    print(f'ERR line {i:03d}')\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )

        self.repo = self.tmp / "esc_repo"
        self.repo.mkdir()
        for args in (
            ["init", "-q"],
            ["config", "user.email", "test@local"],
            ["config", "user.name", "Test"],
        ):
            subprocess.run(["git", *args], cwd=self.repo, check=True)
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "harness.json").write_text(
            json.dumps(
                {
                    "profiles": ["base"],
                    "stop_max_retries": 2,
                    "gates": [
                        {
                            "name": "noisy-gate",
                            "globs": ["**/*.txt"],
                            "command": f'"{sys.executable}" "{gate_script}"',
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.repo / "data.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.repo, check=True)
        (self.repo / "data.txt").write_text("v2\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers -----------------------------------------------------------------

    def _agy_stop(self, conv: str, n: int) -> subprocess.CompletedProcess:
        return run_hook(
            {
                "hookEventName": "Stop",
                "cwd": str(self.repo),
                "conversationId": conv,
                "executionNum": n,
                "continuationActive": n > 0,
                "terminationReason": "NO_TOOL_CALL",
            },
            self.env,
        )

    def _claude_stop(self, session: str, active: bool) -> subprocess.CompletedProcess:
        return run_hook(
            {
                "hook_event_name": "Stop",
                "cwd": str(self.repo),
                "session_id": session,
                "stop_hook_active": active,
            },
            self.env,
        )

    def _agy_pre_invocation(self, conv: str) -> dict:
        r = run_hook(
            {"hookEventName": "PreInvocation", "cwd": str(self.repo), "conversationId": conv, "invocationNum": 0},
            self.env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def _events(self) -> list[dict]:
        path = self.root / "events.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _reports(self) -> list[Path]:
        return sorted((self.root / "state" / "escalations").glob("*.log"))

    def _assert_escalation_text(self, msg: str) -> None:
        self.assertIn("ESCALATION", msg)
        self.assertIn("noisy-gate", msg)
        # Inline view keeps the last 200 lines, well past the 25-line retry tail.
        self.assertIn(f"ERR line {GATE_LINES - 1:03d}", msg)
        self.assertIn(f"ERR line {GATE_LINES - ESCALATE_INLINE:03d}", msg)
        self.assertNotIn(f"ERR line {GATE_LINES - ESCALATE_INLINE - 1:03d}", msg)
        self.assertIn("earlier lines omitted", msg)
        reports = self._reports()
        self.assertEqual(len(reports), 1)
        self.assertIn(f"Full output: {reports[0]}", msg)
        report_text = reports[0].read_text(encoding="utf-8")
        for i in (0, GATE_LINES // 2, GATE_LINES - 1):
            self.assertIn(f"ERR line {i:03d}", report_text)

    # tests -------------------------------------------------------------------

    def test_retry_messages_stay_tail_limited(self) -> None:
        d = json.loads(self._agy_stop("conv-tail", 0).stdout)
        self.assertEqual(d["decision"], "continue")
        self.assertIn(f"ERR line {GATE_LINES - 1:03d}", d["reason"])
        self.assertIn(f"ERR line {GATE_LINES - CONTINUE_TAIL:03d}", d["reason"])
        self.assertNotIn(f"ERR line {GATE_LINES - CONTINUE_TAIL - 1:03d}", d["reason"])

    def test_claude_escalation_shown_via_system_message(self) -> None:
        r1 = self._claude_stop("sess-c", False)
        self.assertEqual(r1.returncode, 2)
        r2 = self._claude_stop("sess-c", True)
        self.assertEqual(r2.returncode, 2)

        r3 = self._claude_stop("sess-c", True)
        self.assertEqual(r3.returncode, 0, "escalation must let Claude stop")
        out = json.loads(r3.stdout)
        self.assertNotIn("decision", out, "must not block the stop")
        self._assert_escalation_text(out["systemMessage"])

    def test_antigravity_escalation_delivered_on_next_pre_invocation(self) -> None:
        self.assertEqual(json.loads(self._agy_stop("conv-a", 0).stdout)["decision"], "continue")
        self.assertEqual(json.loads(self._agy_stop("conv-a", 1).stdout)["decision"], "continue")

        # Nothing pending before the cap is hit.
        self.assertEqual(self._agy_pre_invocation("conv-a"), {})

        r3 = self._agy_stop("conv-a", 2)
        self.assertEqual(json.loads(r3.stdout), {"decision": "allow"})
        self.assertIn("ESCALATION", r3.stderr)

        # Another conversation never sees it.
        self.assertEqual(self._agy_pre_invocation("conv-other"), {})

        steps = self._agy_pre_invocation("conv-a")["injectSteps"]
        shown = steps[0]["errorMessage"]["userMessage"]
        self._assert_escalation_text(shown)
        self.assertEqual(steps[1]["systemMessage"]["systemMessage"], shown)

        # Delivered exactly once.
        self.assertEqual(self._agy_pre_invocation("conv-a"), {})

    def test_escalation_logged_in_full(self) -> None:
        for n in range(3):
            self._agy_stop("conv-log", n)
        events = [e for e in self._events() if e["event"] == "Stop"]
        self.assertEqual([e["outcome"] for e in events], ["continue", "continue", "escalate"])
        for e in events[:2]:
            self.assertLessEqual(len(e["detail"]), 240)
        esc = events[2]
        self.assertGreater(len(esc["detail"]), 240)
        self.assertEqual(esc["rule_id"], "noisy-gate")
        self._assert_escalation_text(esc["detail"])


if __name__ == "__main__":
    unittest.main()
