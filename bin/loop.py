#!/usr/bin/env python3
"""Headless fresh-context outer loop driver (agy -p / claude -p) with JSONL ledger."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path


def tail_ledger(path: Path, n: int = 5) -> str:
    if not path.is_file():
        return "(no prior rounds)"
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    return "\n".join(lines[-n:]) if lines else "(no prior rounds)"


def append_ledger(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_oracle(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    res = subprocess.run(cmd, shell=True, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    out = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
    return res.returncode, "\n".join(out.splitlines()[-30:])


def invoke_agent(runtime: str, prompt: str, cwd: Path, timeout: int) -> tuple[int, str]:
    cmd = ["agy", "-p", prompt] if runtime == "agy" else ["claude", "-p", prompt]
    res = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    return res.returncode, ((res.stdout or "") + "\n" + (res.stderr or "")).strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="Fresh-context deterministic outer loop with JSONL ledger.")
    ap.add_argument("--runtime", choices=("agy", "claude"), default="agy")
    ap.add_argument("--cwd", default=".")
    ap.add_argument("--spec", required=True, help="Path to flat task/spec file")
    ap.add_argument("--oracle", required=True, help="Deterministic verification shell command")
    ap.add_argument("--ledger", default="ledger.jsonl", help="JSONL ledger path (relative to cwd or absolute)")
    ap.add_argument("--max-rounds", type=int, default=6)
    ap.add_argument("--max-rejects", type=int, default=3)
    ap.add_argument("--holdout-cmd", default="", help="Optional holdout command run every K accepted rounds")
    ap.add_argument("--holdout-every", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--dry-run", action="store_true", help="Validate spec, oracle, and ledger without calling an agent")
    args = ap.parse_args()

    cwd = Path(args.cwd).resolve()
    spec_path = Path(args.spec) if Path(args.spec).is_absolute() else cwd / args.spec
    if not spec_path.is_file():
        print(f"error: spec file not found: {spec_path}", file=sys.stderr)
        return 2

    ledger_path = Path(args.ledger) if Path(args.ledger).is_absolute() else cwd / args.ledger
    spec_text = spec_path.read_text(encoding="utf-8", errors="replace")

    if args.dry_run:
        rc, out = run_oracle(args.oracle, cwd, min(args.timeout, 60))
        print(json.dumps({"dry_run": True, "cwd": str(cwd), "spec": str(spec_path), "ledger": str(ledger_path), "oracle_rc": rc, "oracle_tail": out}, indent=2))
        return 0 if rc == 0 else 1

    consecutive_rejects = 0
    accepted_count = 0
    last_oracle_tail = ""

    for rnd in range(1, args.max_rounds + 1):
        prompt = (
            f"Round {rnd}/{args.max_rounds} (fresh context).\n"
            f"Task spec ({spec_path.name}):\n{spec_text}\n\n"
            f"Recent ledger:\n{tail_ledger(ledger_path)}\n\n"
            f"Latest oracle output:\n{last_oracle_tail or '(initial run)'}\n\n"
            "Make ONE minimal, falsifiable change toward passing the oracle. Do not alter unrelated files."
        )
        agent_rc, _ = invoke_agent(args.runtime, prompt, cwd, args.timeout)
        oracle_rc, oracle_tail = run_oracle(args.oracle, cwd, args.timeout)
        last_oracle_tail = oracle_tail

        verdict = "ACCEPT" if (agent_rc == 0 and oracle_rc == 0) else "REJECT"
        row = {
            "ts": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
            "round": rnd,
            "runtime": args.runtime,
            "hypothesis": f"round-{rnd} against {spec_path.name}",
            "oracle_cmd": args.oracle,
            "oracle_rc": oracle_rc,
            "verdict": verdict,
        }
        append_ledger(ledger_path, row)
        print(f"[loop] round={rnd} verdict={verdict} oracle_rc={oracle_rc}")

        if verdict == "ACCEPT":
            accepted_count += 1
            consecutive_rejects = 0
            if args.holdout_cmd and (accepted_count % max(1, args.holdout_every) == 0):
                h_rc, h_out = run_oracle(args.holdout_cmd, cwd, args.timeout)
                append_ledger(ledger_path, {
                    "ts": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
                    "round": rnd,
                    "runtime": args.runtime,
                    "hypothesis": "holdout-check",
                    "oracle_cmd": args.holdout_cmd,
                    "oracle_rc": h_rc,
                    "verdict": "ACCEPT" if h_rc == 0 else "ESCALATE",
                })
                if h_rc != 0:
                    print(f"[loop] holdout failed (rc={h_rc}); escalating.\n{h_out}", file=sys.stderr)
                    return 3
            return 0

        consecutive_rejects += 1
        if consecutive_rejects >= args.max_rejects:
            append_ledger(ledger_path, {
                "ts": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
                "round": rnd,
                "runtime": args.runtime,
                "hypothesis": "reject-cap-reached",
                "oracle_cmd": args.oracle,
                "oracle_rc": oracle_rc,
                "verdict": "ESCALATE",
            })
            print(f"[loop] max_rejects ({args.max_rejects}) reached; escalating to human.", file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
