#!/usr/bin/env python3
"""RRSI telemetry analyzer for Harnesium events.jsonl: rule ROI and pruning candidates."""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.config import get_root


def load_known_rules(root: Path) -> set[str]:
    rules: set[str] = set()
    prof_dir = root / "profiles"
    if not prof_dir.is_dir():
        return rules
    for p in sorted(prof_dir.glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for key in ("deny_shell", "force_ask_shell", "builtin_checks"):
            for item in data.get(key, []):
                if isinstance(item, dict) and item.get("id"):
                    rules.add(str(item["id"]))
        if data.get("clean_room_enabled"):
            rules.add("clean-room.ip-boundary")
        if data.get("hpc_ssh_guard"):
            rules.add("hpc-ssh.remote-write")
    return rules


def main() -> int:
    ap = argparse.ArgumentParser(description="Harnesium RRSI telemetry summary and pruning report.")
    ap.add_argument("command", nargs="?", default="summary", choices=("summary", "prune", "tail"))
    ap.add_argument("-n", type=int, default=15, help="Rows to show for tail")
    args = ap.parse_args()

    root = get_root()
    events_path = root / "events.jsonl"
    rows: list[dict] = []
    if events_path.is_file():
        for ln in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                continue

    if args.command == "tail":
        for r in rows[-args.n :]:
            print(json.dumps(r, ensure_ascii=False))
        return 0

    by_outcome = collections.Counter(r.get("outcome", "?") for r in rows)
    by_repo = collections.Counter(r.get("repo", "?") for r in rows)
    by_rule = collections.Counter(r.get("rule_id", "") for r in rows if r.get("rule_id"))

    if args.command == "summary":
        print(f"events_file: {events_path}")
        print(f"total_events: {len(rows)}")
        print("by_outcome:", dict(by_outcome))
        print("by_repo:", dict(by_repo))
        print("top_rules:", by_rule.most_common(10))
        return 0

    # prune: list profile rules never triggered
    known = load_known_rules(root)
    unused = sorted(known - set(by_rule.keys()))
    print(f"total_events: {len(rows)} | known_profile_rules: {len(known)} | never_triggered: {len(unused)}")
    for rid in unused:
        print(f"  - {rid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
