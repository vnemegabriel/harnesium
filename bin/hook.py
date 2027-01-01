#!/usr/bin/env python3
"""Harnesium dual-runtime hook adapter for Antigravity (hooks.json) and Claude Code (settings.json)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.config import load_config
from engine.escalation import pop_pending, queue_pending
from engine.gates import evaluate_stop
from engine.guard import evaluate_pre_tool
from engine.session import build_session_summary
from engine.telemetry import record_event

_SHELL_TOOLS = {"run_command", "Bash", "bash"}
_WRITE_TOOLS = {
    "write_file",
    "edit_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
    "Write",
    "Edit",
    "MultiEdit",
    "NotebookEdit",
}


def detect_runtime(payload: dict[str, Any]) -> str:
    if any(k in payload for k in ("hookEventName", "toolCall", "continuationActive", "workspacePaths", "conversationId")):
        return "antigravity"
    return "claude"


def detect_event(payload: dict[str, Any], cli_event: str | None) -> str:
    ev = payload.get("hookEventName") or payload.get("hook_event_name") or cli_event or ""
    if ev:
        return str(ev)
    if "toolCall" in payload or "tool_name" in payload:
        return "PreToolUse"
    if "continuationActive" in payload or "stop_hook_active" in payload or "terminationReason" in payload:
        return "Stop"
    return "SessionStart"


def extract_cwd(payload: dict[str, Any]) -> str:
    cwd = payload.get("cwd")
    if cwd:
        return str(cwd)
    ws = payload.get("workspacePaths")
    if isinstance(ws, list) and ws:
        return str(ws[0])
    return ""


def normalize_tool(payload: dict[str, Any], runtime: str) -> tuple[str, dict[str, Any]]:
    if runtime == "antigravity":
        tc = payload.get("toolCall") or {}
        name = str(tc.get("name", ""))
        args = tc.get("args") or {}
    else:
        name = str(payload.get("tool_name", ""))
        args = payload.get("tool_input") or {}
    if not isinstance(args, dict):
        args = {}
    if name in _SHELL_TOOLS:
        return "shell", args
    if name in _WRITE_TOOLS:
        return "write", args
    return "other", args


def emit_json(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--event", default=None)
    ns, _ = parser.parse_known_args()

    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    runtime = detect_runtime(payload)
    event = detect_event(payload, ns.event)

    if event == "PreInvocation":
        # Antigravity only. Runs before every model call, so it skips config loading entirely.
        pending = pop_pending(str(payload.get("conversationId") or "default"))
        if pending:
            emit_json(
                {
                    "injectSteps": [
                        {"errorMessage": {"userMessage": pending}},
                        {"systemMessage": {"systemMessage": pending}},
                    ]
                }
            )
        else:
            emit_json({})
        return 0

    cwd = extract_cwd(payload)
    cfg = load_config(cwd)

    if event == "SessionStart":
        summary = build_session_summary(cfg)
        if runtime == "antigravity":
            emit_json({"injectSteps": [{"systemMessage": {"systemMessage": summary}}]})
        else:
            sys.stdout.write(summary + "\n")
        return 0

    if event == "PreToolUse":
        action, args = normalize_tool(payload, runtime)
        decision, rule_id, reason = evaluate_pre_tool(action, args, cfg)

        if decision in ("deny", "force_ask"):
            record_event(
                runtime=runtime,
                event="PreToolUse",
                repo=cfg["repo_name"],
                outcome=decision,
                rule_id=rule_id,
                detail=reason,
            )

        if runtime == "antigravity":
            out: dict[str, Any] = {"decision": decision}
            if reason:
                out["reason"] = reason
            emit_json(out)
            return 0

        # Claude Code wire format
        if decision == "deny":
            sys.stderr.write(reason + "\n")
            return 2
        if decision == "force_ask":
            emit_json(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": reason,
                    }
                }
            )
            return 0
        return 0

    if event == "Stop":
        session_id = str(payload.get("conversationId") or payload.get("session_id") or "default")
        term_reason = str(payload.get("terminationReason") or "")
        exec_num = int(payload.get("executionNum") or 0)
        outcome, rule_id, msg = evaluate_stop(
            cfg,
            session_id=session_id,
            termination_reason=term_reason,
            execution_num=exec_num,
        )

        if outcome in ("continue", "escalate") or rule_id in ("stop.pass", "stop.budget-exhausted"):
            logged_outcome = (
                "budget_exhausted"
                if rule_id == "stop.budget-exhausted"
                else (outcome if outcome != "allow" else "pass")
            )
            record_event(
                runtime=runtime,
                event="Stop",
                repo=cfg["repo_name"],
                outcome=logged_outcome,
                rule_id=rule_id,
                detail=msg,
                detail_limit=None if outcome == "escalate" else 240,
            )

        if runtime == "antigravity":
            if outcome == "continue":
                emit_json({"decision": "continue", "reason": msg})
                return 0
            if outcome == "escalate":
                # Stop output has no human-visible field; deliver on the next PreInvocation.
                queue_pending(session_id, msg)
                sys.stderr.write(msg + "\n")
            emit_json({"decision": "allow"})
            return 0

        # Claude Code wire format
        if outcome == "continue":
            sys.stderr.write(msg + "\n")
            return 2
        if outcome == "escalate":
            # systemMessage is shown to the user; exit 0 lets Claude stop.
            emit_json({"systemMessage": msg})
        return 0

    # Unknown event: fail open cleanly
    if runtime == "antigravity":
        emit_json({})
    return 0


if __name__ == "__main__":
    sys.exit(main())
