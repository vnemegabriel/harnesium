#!/usr/bin/env python3
"""Generate a compact (~20-line) cross-agent/cross-model handoff snapshot."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.acceptance import load_acceptance, validate_acceptance
from engine.config import load_config
from engine.memory import list_memories, recent_antigravity_chats, stale_memories


def _git_lines(repo_root: Path) -> tuple[str, int, str]:
    if not (repo_root / ".git").exists():
        return "no-git", 0, "(not a git repo)"
    def _run(args: list[str]) -> str:
        try:
            r = subprocess.run(
                ["git", "-C", str(repo_root), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
            )
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    branch = _run(["branch", "--show-current"]) or "detached"
    status = _run(["status", "--porcelain"])
    dirty = len([ln for ln in status.splitlines() if ln.strip()])
    last = _run(["log", "-1", "--oneline"]) or "(no commits)"
    return branch, dirty, last


def build_handoff(repo_root: Path, next_step: str = "") -> str:
    cfg = load_config(str(repo_root))
    branch, dirty, last_commit = _git_lines(repo_root)
    lines: list[str] = [
        f"# Handoff: {cfg['repo_name']}",
        f"- Repo: `{repo_root}` | branch: `{branch}` | dirty: `{dirty}`",
        f"- Last commit: {last_commit}",
        f"- Profiles: {', '.join(cfg.get('profiles', ['base']))}",
    ]

    acc = load_acceptance(repo_root)
    val = validate_acceptance(acc, profiles=cfg.get("profiles", ["base"]))
    if val["complete"]:
        lines.append(f"- Acceptance: COMPLETE — goal: {acc.get('goal', '')[:90]}")
    else:
        top_src = ", ".join(s["id"] for s in val["suggested_sources"][:2])
        lines.append(f"- Acceptance: INCOMPLETE ({len(val['issues'])} gaps; cite: {top_src})")

    mems = list_memories(repo_name=cfg["repo_name"], include_global=False)
    stale = stale_memories(repo_root, repo_name=cfg["repo_name"])
    if mems:
        names = ", ".join(m["name"] for m in mems[:6])
        lines.append(f"- Memory ({len(mems)} active, {len(stale)} stale): {names}")

    ledger = repo_root / "ledger.jsonl"
    if ledger.is_file():
        try:
            rows = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
            for raw in rows[-2:]:
                obj = json.loads(raw)
                lines.append(
                    f"- Ledger r{obj.get('round', '?')} {obj.get('verdict', '?')}: "
                    f"{str(obj.get('hypothesis', ''))[:80]}"
                )
        except (OSError, json.JSONDecodeError):
            pass

    chats = recent_antigravity_chats(workspace_path=str(repo_root), limit=3)
    if chats:
        lines.append("- Recent chats:")
        for c in chats:
            lines.append(f"  - {c['date']} {c['title'][:64]} ({c['link']})")

    if next_step:
        lines.append(f"- Next step: {next_step}")
    return "\n".join(lines[:20])


def main() -> int:
    p = argparse.ArgumentParser(description="Print a ~20-line handoff snapshot for switching agents/models.")
    p.add_argument("--repo-root", default=".")
    p.add_argument("--next", dest="next_step", default="")
    p.add_argument("--out", default=None, help="Optional file path to write the handoff snapshot.")
    args = p.parse_args()

    text = build_handoff(Path(args.repo_root).resolve(), next_step=args.next_step)
    if args.out:
        out_path = Path(args.out)
        out_path.write_text(text + "\n", encoding="utf-8")
        print(f"Wrote handoff: {out_path}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
