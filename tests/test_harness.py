"""End-to-end unit tests for Harnesium dual-runtime hook engine, checks, and CLI tools."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HARNESIUM_ROOT = Path(__file__).resolve().parent.parent
HOOK_BIN = HARNESIUM_ROOT / "bin" / "hook.py"
LOOP_BIN = HARNESIUM_ROOT / "bin" / "loop.py"
RRSI_BIN = HARNESIUM_ROOT / "bin" / "rrsi.py"


def run_hook(payload: dict, env_override: dict[str, str], event_arg: str | None = None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(HOOK_BIN)]
    if event_arg:
        cmd += ["--event", event_arg]
    env = os.environ.copy()
    env.update(env_override)
    return subprocess.run(
        cmd,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )


class TestHarnesium(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="harnesium_test_"))
        self.fake_root = self.tmp / "harnesium_state_root"
        self.fake_root.mkdir()
        # Copy real profiles into isolated temp root so tests never pollute real events.jsonl/state
        shutil.copytree(HARNESIUM_ROOT / "profiles", self.fake_root / "profiles")
        (self.fake_root / "local_repos.json").write_text("{}", encoding="utf-8")
        self.env = {"HARNESIUM_ROOT": str(self.fake_root)}

        self.repo = self.tmp / "sample_repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@local"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=self.repo, check=True)
        (self.repo / "README.md").write_text("# Sample\n[Status](STATUS.md)\n", encoding="utf-8")
        (self.repo / "STATUS.md").write_text("# Status\n- Active milestone: validation\n", encoding="utf-8")
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "harness.json").write_text(
            json.dumps(
                {
                    "profiles": ["base", "openfoam", "markdown-docs", "clean-room", "hpc-ssh"],
                    "hpc_hosts": ["hpc-cluster"],
                    "state_files": ["STATUS.md"],
                    "read_only": ["build/generated/"],
                    "clean_room_deny_regex": [r"\bPROPRIETARY_VENDOR\b", r"\bRESTRICTED_LAB\b"],
                    "stop_max_retries": 2,
                }
            ),
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=self.repo, check=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_session_start_both_runtimes(self) -> None:
        agy = run_hook({"hookEventName": "SessionStart", "cwd": str(self.repo)}, self.env)
        self.assertEqual(agy.returncode, 0)
        data = json.loads(agy.stdout)
        msg = data["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("sample_repo", msg)
        self.assertIn("openfoam", msg)
        self.assertLessEqual(len(msg.splitlines()), 8)

        claude = run_hook({"hook_event_name": "SessionStart", "cwd": str(self.repo)}, self.env)
        self.assertEqual(claude.returncode, 0)
        self.assertIn("[harnesium]", claude.stdout)
        self.assertLessEqual(len(claude.stdout.strip().splitlines()), 8)

    def test_pre_tool_read_only_deny_both_runtimes(self) -> None:
        target = str(self.repo / "build" / "generated" / "out.csv")
        agy = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {"name": "write_file", "args": {"Path": target, "Content": "x"}},
            },
            self.env,
        )
        self.assertEqual(agy.returncode, 0)
        self.assertEqual(json.loads(agy.stdout)["decision"], "deny")

        claude = run_hook(
            {
                "hook_event_name": "PreToolUse",
                "cwd": str(self.repo),
                "tool_name": "Edit",
                "tool_input": {"file_path": target, "new_string": "x"},
            },
            self.env,
        )
        self.assertEqual(claude.returncode, 2)
        self.assertIn("read_only", claude.stderr)

    def test_pre_tool_clean_room_deny(self) -> None:
        agy = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "write_file",
                    "args": {
                        "Path": str(self.repo / "notes.md"),
                        "Content": "Copied from PROPRIETARY_VENDOR internal repo",
                    },
                },
            },
            self.env,
        )
        res = json.loads(agy.stdout)
        self.assertEqual(res["decision"], "deny")
        self.assertIn("clean-room", res["reason"])

    def test_hpc_ssh_host_scoping_and_guards(self) -> None:
        # Read-only SSH to guarded host passes
        ro = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ssh hpc-cluster 'tmux ls && tail -n 20 ~/log.sweep-1'"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(ro.stdout)["decision"], "allow")

        # Non-read-only SSH to guarded host prompts force_ask
        mut = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ssh hpc-cluster 'tmux new -d ./run_sweep.sh'"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(mut.stdout)["decision"], "force_ask")

        # Non-read-only SSH to an unconfigured host is allowed when hpc_hosts is scoped
        other = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ssh dev-sandbox 'mkdir -p /tmp/test'"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(other.stdout)["decision"], "allow")

        # Deleting ~/runs-* is hard-denied regardless of host
        rm = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ssh hpc-cluster 'rm -rf ~/runs-prod-01'"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(rm.stdout)["decision"], "deny")

        # Empty hpc_hosts guards any SSH host
        all_hosts_repo = self.tmp / "all_hosts_repo"
        all_hosts_repo.mkdir()
        (all_hosts_repo / ".agents").mkdir()
        (all_hosts_repo / ".agents" / "harness.json").write_text(
            json.dumps({"profiles": ["base", "hpc-ssh"]}),
            encoding="utf-8",
        )
        any_host = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(all_hosts_repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "ssh any-cluster 'sbatch job.slurm'"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(any_host.stdout)["decision"], "force_ask")

    def test_pre_tool_no_verify_and_openfoam_stage_deny(self) -> None:
        nv = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify -m x"}},
            },
            self.env,
        )
        self.assertEqual(json.loads(nv.stdout)["decision"], "deny")

        of = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "git add constant/polyMesh/points"}},
            },
            self.env,
        )
        self.assertEqual(json.loads(of.stdout)["decision"], "deny")

    def test_stop_hash_skip_glob_fail_and_retry_cap(self) -> None:
        # Clean repo -> allow & write last_green
        p1 = {
            "hookEventName": "Stop",
            "cwd": str(self.repo),
            "conversationId": "conv-1",
            "executionNum": 0,
            "terminationReason": "NO_TOOL_CALL",
        }
        r1 = run_hook(p1, self.env)
        self.assertEqual(json.loads(r1.stdout)["decision"], "allow")

        # Introduce broken link in README.md -> Stop blocks try 1 and try 2, escalates (allows) on try 3
        (self.repo / "README.md").write_text("# Sample\n[Broken](missing_doc.md)\n", encoding="utf-8")
        r_try1 = run_hook(p1, self.env)
        d1 = json.loads(r_try1.stdout)
        self.assertEqual(d1["decision"], "continue")
        self.assertIn("missing_doc.md", d1["reason"])

        p2 = dict(p1, executionNum=1, continuationActive=True)
        r_try2 = run_hook(p2, self.env)
        self.assertEqual(json.loads(r_try2.stdout)["decision"], "continue")

        p3 = dict(p1, executionNum=2, continuationActive=True)
        r_try3 = run_hook(p3, self.env)
        self.assertEqual(json.loads(r_try3.stdout)["decision"], "allow")

        # Fix link -> passes and updates last_green
        (self.repo / "README.md").write_text("# Sample\n[Status](STATUS.md)\n", encoding="utf-8")
        r_ok = run_hook(p1, self.env)
        self.assertEqual(json.loads(r_ok.stdout)["decision"], "allow")

    def test_openfoam_hygiene_checks(self) -> None:
        # awk without LC_ALL=C triggers Stop continue
        (self.repo / "calc.sh").write_text("#!/usr/bin/env bash\nawk '{print $1}' data.txt\n", encoding="utf-8")
        r = run_hook(
            {"hookEventName": "Stop", "cwd": str(self.repo), "conversationId": "conv-of", "executionNum": 0},
            self.env,
        )
        d = json.loads(r.stdout)
        self.assertEqual(d["decision"], "continue")
        self.assertIn("LC_ALL=C", d["reason"])

        # Fix with LC_ALL=C -> passes
        (self.repo / "calc.sh").write_text(
            "#!/usr/bin/env bash\nLC_ALL=C awk '{print $1}' data.txt\n", encoding="utf-8"
        )
        r2 = run_hook(
            {"hookEventName": "Stop", "cwd": str(self.repo), "conversationId": "conv-of", "executionNum": 0},
            self.env,
        )
        self.assertEqual(json.loads(r2.stdout)["decision"], "allow")

    def test_local_repos_fallback(self) -> None:
        team_repo = self.tmp / "team_repo"
        team_repo.mkdir()
        (self.fake_root / "local_repos.json").write_text(
            json.dumps({str(team_repo): {"profiles": ["base", "clean-room"], "clean_room_deny_regex": ["SECRET_IP"]}}),
            encoding="utf-8",
        )
        r = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(team_repo),
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": str(team_repo / "a.txt"), "Content": "contains SECRET_IP"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(r.stdout)["decision"], "deny")

    def test_rrsi_and_loop_dry_run(self) -> None:
        # Generate one telemetry event
        run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {"name": "run_command", "args": {"CommandLine": "sudo ls"}},
            },
            self.env,
        )
        env = os.environ.copy()
        env.update(self.env)
        rrsi = subprocess.run(
            [sys.executable, str(RRSI_BIN), "summary"], capture_output=True, text=True, env=env, check=True
        )
        self.assertIn("total_events: 1", rrsi.stdout)

        loop = subprocess.run(
            [sys.executable, str(LOOP_BIN), "--dry-run", "--cwd", str(self.repo), "--spec", "STATUS.md", "--oracle", "echo ok"],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        self.assertEqual(json.loads(loop.stdout)["oracle_rc"], 0)

    def test_no_hardcoded_home_paths_in_tracked_files(self) -> None:
        """Portability guard: tracked repository files must not embed machine-specific /home/<user> paths."""
        skip_dirs = {".git", "state", "__pycache__", ".pytest_cache"}
        skip_files = {"events.jsonl", "local_repos.json"}
        home_re = re.compile(r"/home/[A-Za-z0-9._-]+")
        hits: list[str] = []
        for path in HARNESIUM_ROOT.rglob("*"):
            if any(part in skip_dirs for part in path.parts):
                continue
            if not path.is_file() or path.name in skip_files:
                continue
            if path.resolve() == Path(__file__).resolve():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                if home_re.search(line):
                    hits.append(f"{path.relative_to(HARNESIUM_ROOT)}:{lineno}: {line.strip()[:100]}")
        self.assertEqual(hits, [], f"Hardcoded /home/<user> paths found:\n" + "\n".join(hits))

    def test_antigravity_write_tools_and_args_enforced(self) -> None:
        target = str(self.repo / "build" / "generated" / "mesh.csv")
        # write_to_file targeting read_only path -> deny
        w = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": target, "CodeContent": "a,b\n1,2\n"},
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(w.stdout)["decision"], "deny")

        # replace_file_content violating clean-room -> deny
        r = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "replace_file_content",
                    "args": {
                        "TargetFile": str(self.repo / "notes.md"),
                        "ReplacementContent": "Taken from PROPRIETARY_VENDOR docs",
                    },
                },
            },
            self.env,
        )
        res_r = json.loads(r.stdout)
        self.assertEqual(res_r["decision"], "deny")
        self.assertIn("clean-room", res_r["reason"])

        # multi_replace_file_content chunk violating clean-room -> deny
        m = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "multi_replace_file_content",
                    "args": {
                        "TargetFile": str(self.repo / "notes.md"),
                        "ReplacementChunks": [
                            {"ReplacementContent": "clean chunk"},
                            {"ReplacementContent": "contains RESTRICTED_LAB ref"},
                        ],
                    },
                },
            },
            self.env,
        )
        res_m = json.loads(m.stdout)
        self.assertEqual(res_m["decision"], "deny")
        self.assertIn("clean-room", res_m["reason"])

    def test_chained_ssh_second_invocation_guarded(self) -> None:
        # First ssh is read-only, second ssh mutates -> must still trigger force_ask
        chained = run_hook(
            {
                "hookEventName": "PreToolUse",
                "cwd": str(self.repo),
                "toolCall": {
                    "name": "run_command",
                    "args": {
                        "CommandLine": "ssh hpc-cluster 'ls ~/runs' && ssh hpc-cluster 'touch ~/mutated.txt'"
                    },
                },
            },
            self.env,
        )
        self.assertEqual(json.loads(chained.stdout)["decision"], "force_ask")

    def test_stop_budget_exhausted_does_not_cache_last_green(self) -> None:
        budget_repo = self.tmp / "budget_repo"
        budget_repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=budget_repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@local"], cwd=budget_repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=budget_repo, check=True)
        (budget_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        (budget_repo / ".agents").mkdir()
        (budget_repo / ".agents" / "harness.json").write_text(
            json.dumps(
                {
                    "profiles": ["base"],
                    "stop_budget_seconds": 0,
                    "gates": [
                        {"name": "unit-tests", "globs": ["**/*.py"], "command": "echo should-not-cache"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=budget_repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=budget_repo, check=True)

        # Modify app.py so Stop gate has a matching gate that gets skipped by 0s budget
        (budget_repo / "app.py").write_text("x = 2\n", encoding="utf-8")
        r = run_hook(
            {"hookEventName": "Stop", "cwd": str(budget_repo), "conversationId": "conv-budget"},
            self.env,
        )
        self.assertEqual(json.loads(r.stdout)["decision"], "allow")
        # Must NOT have cached any .last_green file for this repo
        last_greens = list((self.fake_root / "state").glob("*.last_green"))
        self.assertEqual(last_greens, [])
        # Telemetry must record budget_exhausted
        events = (self.fake_root / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn("stop.budget-exhausted", events)

    def test_session_start_acceptance_is_opt_in(self) -> None:
        # Default repo without acceptance.json or require_acceptance should NOT spam [acceptance] INCOMPLETE
        r1 = run_hook({"hookEventName": "SessionStart", "cwd": str(self.repo)}, self.env)
        msg1 = json.loads(r1.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertNotIn("[acceptance]", msg1)

        # Opting in via require_acceptance: true surfaces the reminder
        manifest_path = self.repo / ".agents" / "harness.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["require_acceptance"] = True
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        r2 = run_hook({"hookEventName": "SessionStart", "cwd": str(self.repo)}, self.env)
        msg2 = json.loads(r2.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("[acceptance] INCOMPLETE", msg2)

    def test_rrsi_prune_separates_safety_from_checks(self) -> None:
        env = os.environ.copy()
        env.update(self.env)
        rrsi = subprocess.run(
            [sys.executable, str(RRSI_BIN), "prune"], capture_output=True, text=True, env=env, check=True
        )
        self.assertIn("Prune candidates (checks/advisory rules never triggered):", rrsi.stdout)
        self.assertIn("Safety guardrails (never triggered — keep by default):", rrsi.stdout)
        checks_section, safety_section = rrsi.stdout.split(
            "Safety guardrails (never triggered — keep by default):", 1
        )
        self.assertIn("markdown-docs.links", checks_section)
        self.assertIn("base.no-root-rm", safety_section)
        self.assertNotIn("base.no-root-rm", checks_section)


if __name__ == "__main__":
    unittest.main()
