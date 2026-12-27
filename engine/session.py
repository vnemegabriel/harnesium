"""Compact SessionStart context builder (hard-capped at 14 lines)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from engine.acceptance import load_acceptance, validate_acceptance
from engine.memory import list_memories, recent_antigravity_chats, stale_memories


def _git_info(repo_root: Path) -> tuple[str, int]:
    branch = "no-git"
    dirty = 0
    if not (repo_root / ".git").exists():
        return branch, dirty
    try:
        b = subprocess.run(
            ["git", "-C", str(repo_root), "branch", "--show-current"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if b.returncode == 0 and b.stdout.strip():
            branch = b.stdout.strip()
        s = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if s.returncode == 0:
            dirty = len([ln for ln in s.stdout.splitlines() if ln.strip()])
    except (OSError, subprocess.SubprocessError):
        pass
    return branch, dirty


def build_session_summary(cfg: dict[str, Any]) -> str:
    repo_str = cfg.get("repo_root", "")
    profiles = ",".join(cfg.get("profiles", ["base"]))
    if not repo_str:
        return f"[harnesium] workspace=none profiles={profiles}"

    repo_root = Path(repo_str)
    branch, dirty = _git_info(repo_root)
    lines: list[str] = [
        f"[harnesium] repo={cfg['repo_name']} profiles={profiles} branch={branch} dirty={dirty}"
    ]

    # Pull up to 4 concise lines from declared state_files
    for rel in cfg.get("state_files", []):
        if len(lines) >= 6:
            break
        p = repo_root / rel
        if not p.is_file():
            continue
        try:
            raw = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        picked = 0
        for ln in raw:
            s = ln.strip()
            if not s or s.startswith("---"):
                continue
            lines.append(f"[state:{rel}] {s[:110]}")
            picked += 1
            if picked >= 2 or len(lines) >= 6:
                break

    # Pull last 2 rows from repo ledger.jsonl if present
    ledger = repo_root / "ledger.jsonl"
    if ledger.is_file() and len(lines) < 8:
        try:
            rows = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
            for raw_row in rows[-2:]:
                if len(lines) >= 8:
                    break
                obj = json.loads(raw_row)
                r = obj.get("round", "?")
                v = obj.get("verdict", "?")
                hyp = str(obj.get("hypothesis", ""))[:70]
                lines.append(f"[ledger] r{r} {v}: {hyp}")
        except (OSError, json.JSONDecodeError):
            pass

    # Acceptance criteria status (only shown when repo defines acceptance or explicitly opts in)
    acc = load_acceptance(repo_root)
    if (acc or cfg.get("require_acceptance")) and len(lines) < 11:
        val = validate_acceptance(acc, profiles=cfg.get("profiles", ["base"]))
        if val["complete"]:
            lines.append(f"[acceptance] COMPLETE goal={str(acc.get('goal', ''))[:70]}")
        else:
            cite = ", ".join(s["id"] for s in val["suggested_sources"][:2])
            lines.append(f"[acceptance] INCOMPLETE ({len(val['issues'])} gaps; cite: {cite})")

    # Active persistent memory index for this repo
    mem_items = list_memories(repo_name=cfg["repo_name"], include_global=False)
    if mem_items and len(lines) < 12:
        names = ", ".join(it["name"] for it in mem_items[:6])
        if len(mem_items) > 6:
            names += f" (+{len(mem_items) - 6})"
        stale = stale_memories(repo_root, repo_name=cfg["repo_name"])
        stale_tag = f" stale={len(stale)}" if stale else ""
        lines.append(f"[memory:{cfg['repo_name']}]{stale_tag} {names}")

    # Last 3 Antigravity chats for this workspace (read-only FTS DB)
    recent = recent_antigravity_chats(workspace_path=str(repo_root), limit=3)
    for chat in recent:
        if len(lines) >= 15:
            break
        title = chat["title"][:64]
        lines.append(f"[chat] {chat['date']} {title} ({chat['link']})")

    return "\n".join(lines[:15])
