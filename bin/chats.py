#!/usr/bin/env python3
"""Read-only cross-chat search over Antigravity FTS5 and historical Claude sessions."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.memory import (
    recent_antigravity_chats,
    search_antigravity_chats,
    search_claude_sessions,
)


def main() -> int:
    p = argparse.ArgumentParser(description="Search past chats across Antigravity and Claude Code.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("recent", help="List recent Antigravity chats.")
    p_rec.add_argument("--workspace", default=None, help="Filter by workspace path substring.")
    p_rec.add_argument("--limit", type=int, default=10)

    p_s = sub.add_parser("search", help="Full-text search past chats.")
    p_s.add_argument("query")
    p_s.add_argument("--source", choices=("all", "antigravity", "claude"), default="all")
    p_s.add_argument("--limit", type=int, default=10)

    args = p.parse_args()

    if args.cmd == "recent":
        chats = recent_antigravity_chats(workspace_path=args.workspace, limit=args.limit)
        if not chats:
            print("No recent Antigravity chats found.")
            return 0
        for c in chats:
            print(f"{c['date']} [{c['steps']} steps] {c['title']} -> {c['link']}")
        return 0

    if args.cmd == "search":
        rows = []
        if args.source in ("all", "antigravity"):
            rows.extend(search_antigravity_chats(args.query, limit=args.limit))
        if args.source in ("all", "claude"):
            rows.extend(search_claude_sessions(args.query, limit=args.limit))
        if not rows:
            print("No matching chats found.")
            return 0
        for r in rows[: args.limit]:
            print(f"[{r['source']}] {r['date']} {r['title']} -> {r['link']}")
            if r.get("snippet"):
                print(f"  {r['snippet']}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
