#!/usr/bin/env python3
"""Black-box smoke test: drive bin/hook.py exactly as a runtime would (stdin JSON -> stdout/exit code).

Runs against a throwaway git repo and an isolated HARNESIUM_ROOT so it never touches real state.
Exits non-zero with a readable message on the first failed expectation. Stdlib only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "bin" / "hook.py"


def run(payload: dict, env: dict[str, str], event: str) -> subprocess.CompletedProcess:
    # Bytes in, bytes out: mimic a runtime that writes UTF-8 to the hook's stdin.
    return subprocess.run(
        [sys.executable, str(HOOK), "--event", event],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=30,
    )


def check(cond: bool, label: str, res: subprocess.CompletedProcess) -> None:
    if cond:
        print(f"ok   {label}")
        return
    print(f"FAIL {label}\n  rc={res.returncode}\n  stdout={res.stdout!r}\n  stderr={res.stderr!r}")
    sys.exit(1)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="harnesium smoke "))  # space in path on purpose
    try:
        state = tmp / "state root"
        shutil.copytree(ROOT / "profiles", state / "profiles")
        repo = tmp / "repo ñ"  # non-ASCII + space in path on purpose
        (repo / ".agents").mkdir(parents=True)
        (repo / ".agents" / "harness.json").write_text(
            json.dumps({"profiles": ["base"], "read_only": ["build/generated/"]}), encoding="utf-8"
        )
        (repo / "README.md").write_text("# smoke\n", encoding="utf-8")
        for cmd in (["init", "-q"], ["config", "user.email", "smoke@local"], ["config", "user.name", "smoke"],
                    ["add", "."], ["commit", "-qm", "init"]):
            subprocess.run(["git", *cmd], cwd=repo, check=True)

        env = os.environ.copy()
        env["HARNESIUM_ROOT"] = str(state)
        cwd = str(repo)

        r = run({"hook_event_name": "SessionStart", "cwd": cwd}, env, "SessionStart")
        check(r.returncode == 0 and b"[harnesium]" in r.stdout, "claude SessionStart", r)

        r = run({"hookEventName": "SessionStart", "cwd": cwd}, env, "SessionStart")
        check(r.returncode == 0 and "injectSteps" in json.loads(r.stdout.decode("utf-8")),
              "antigravity SessionStart", r)

        r = run({"hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": "Bash",
                 "tool_input": {"command": "git push origin main"}}, env, "PreToolUse")
        check(r.returncode == 2 and b"push" in r.stderr, "claude deny git push", r)

        r = run({"hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": "Bash",
                 "tool_input": {"command": "echo héllo"}}, env, "PreToolUse")
        check(r.returncode == 0, "claude allow non-ASCII command", r)

        target = str(repo / "build" / "generated" / "out.csv")
        r = run({"hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": "Write",
                 "tool_input": {"file_path": target, "content": "x"}}, env, "PreToolUse")
        check(r.returncode == 2 and b"read_only" in r.stderr, "claude deny read_only (native abs path)", r)

        r = run({"hookEventName": "PreToolUse", "cwd": cwd,
                 "toolCall": {"name": "write_file", "args": {"Path": target, "Content": "ünïcode"}}},
                env, "PreToolUse")
        check(r.returncode == 0 and json.loads(r.stdout.decode("utf-8"))["decision"] == "deny",
              "antigravity deny read_only", r)

        r = run({"hook_event_name": "Stop", "cwd": cwd, "session_id": "smoke", "stop_hook_active": False},
                env, "Stop")
        check(r.returncode == 0, "claude Stop on clean tree", r)

        check((state / "events.jsonl").is_file(), "telemetry written to HARNESIUM_ROOT", r)
        print("smoke: all checks passed")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
