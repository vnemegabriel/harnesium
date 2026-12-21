#!/usr/bin/env python3
"""CLI for harnesium persistent Markdown memory store."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.memory import add_memory, list_memories, search_memories, stale_memories


def main() -> int:
    p = argparse.ArgumentParser(description="Manage persistent Markdown memory notes.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List active memory notes.")
    p_list.add_argument("--repo", default=None)
    p_list.add_argument("--no-global", action="store_true")

    p_search = sub.add_parser("search", help="Search memory notes.")
    p_search.add_argument("query")
    p_search.add_argument("--repo", default=None)
    p_search.add_argument("--limit", type=int, default=10)

    p_add = sub.add_parser("add", help="Add or update a memory note.")
    p_add.add_argument("--scope", required=True, help="global or project:<repo>")
    p_add.add_argument("--name", required=True)
    p_add.add_argument("--description", default="")
    p_add.add_argument("--text", required=True)

    p_stale = sub.add_parser("stale", help="Flag notes older than repo truth files.")
    p_stale.add_argument("--repo-root", default=".")
    p_stale.add_argument("--repo", default=None)

    args = p.parse_args()

    if args.cmd == "list":
        items = list_memories(repo_name=args.repo, include_global=not args.no_global)
        if not items:
            print("No memories found.")
            return 0
        for it in items:
            print(f"[{it['scope']}] {it['name']} — {it['description']}")
        return 0

    if args.cmd == "search":
        hits = search_memories(args.query, repo_name=args.repo, limit=args.limit)
        if not hits:
            print("No matching memories.")
            return 0
        for h in hits:
            print(f"[{h['scope']}] {h['name']} (score={h['score']}): {h['snippet']}")
        return 0

    if args.cmd == "add":
        path = add_memory(args.scope, args.name, args.text, description=args.description)
        print(f"Saved: {path}")
        return 0

    if args.cmd == "stale":
        root = Path(args.repo_root).resolve()
        items = stale_memories(root, repo_name=args.repo)
        if not items:
            print("No stale memories detected.")
            return 0
        for it in items:
            print(f"STALE {it['name']} ({it['age_days']}d older than {it['newer_truth_file']}): {it['path']}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
