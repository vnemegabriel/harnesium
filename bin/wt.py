#!/usr/bin/env python3
"""Git worktree manager with a minimal HTML and terminal progress visualizer."""
from __future__ import annotations

import argparse
import html
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.acceptance import load_acceptance, validate_acceptance
from engine.config import load_config


def _git(cwd: Path, args: list[str], timeout: int = 10) -> tuple[int, str]:
    try:
        r = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def _slug(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-") or "task"


def _repo_root(raw: str) -> Path:
    start = Path(raw).resolve()
    rc, out = _git(start, ["rev-parse", "--show-toplevel"])
    return Path(out).resolve() if rc == 0 and out else start


def _worktree_base(repo_root: Path) -> Path:
    return repo_root.parent / ".worktrees" / repo_root.name


def _parse_worktrees(repo_root: Path) -> list[dict[str, str]]:
    rc, out = _git(repo_root, ["worktree", "list", "--porcelain"])
    if rc != 0:
        return []
    entries: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for ln in out.splitlines():
        if not ln.strip():
            if cur:
                entries.append(cur)
                cur = {}
            continue
        if " " in ln:
            k, v = ln.split(" ", 1)
            cur[k] = v.strip()
        else:
            cur[ln.strip()] = "true"
    if cur:
        entries.append(cur)
    return entries


def _default_base(repo_root: Path) -> str:
    for cand in ("main", "master"):
        rc, _ = _git(repo_root, ["show-ref", "--verify", f"refs/heads/{cand}"])
        if rc == 0:
            return cand
    return "HEAD"


def collect_status(repo_root: Path, base_ref: str | None = None) -> list[dict[str, Any]]:
    base = base_ref or _default_base(repo_root)
    rows: list[dict[str, Any]] = []
    for wt in _parse_worktrees(repo_root):
        wt_path = Path(wt.get("worktree", ""))
        if not wt_path.exists():
            continue
        ref = wt.get("branch", "")
        branch = ref.removeprefix("refs/heads/") if ref else "(detached)"
        _, dirty_out = _git(wt_path, ["status", "--porcelain"])
        dirty = len([ln for ln in dirty_out.splitlines() if ln.strip()])
        _, last_commit = _git(wt_path, ["log", "-1", "--format=%h %cs %s"])
        ahead, behind = 0, 0
        rc_ab, ab_out = _git(wt_path, ["rev-list", "--left-right", "--count", f"{base}...HEAD"])
        if rc_ab == 0 and ab_out:
            parts = ab_out.split()
            if len(parts) == 2:
                behind, ahead = int(parts[0]), int(parts[1])
        cfg = load_config(str(wt_path))
        acc = load_acceptance(wt_path)
        val = validate_acceptance(acc, profiles=cfg.get("profiles", ["base"]))
        rows.append(
            {
                "branch": branch,
                "path": str(wt_path),
                "ahead": ahead,
                "behind": behind,
                "dirty": dirty,
                "acceptance": val["status"],
                "gaps": len(val["issues"]),
                "goal": str(acc.get("goal", ""))[:80],
                "last_commit": last_commit[:90],
            }
        )
    return rows


def render_text(rows: list[dict[str, Any]], base: str) -> str:
    if not rows:
        return "No worktrees found."
    header = f"{'BRANCH':<28} {'+' + base + '/-':<10} {'DIRTY':<6} {'ACCEPTANCE':<12} LAST COMMIT"
    lines = [header, "-" * len(header)]
    for r in rows:
        ab = f"+{r['ahead']}/-{r['behind']}"
        lines.append(f"{r['branch'][:28]:<28} {ab:<10} {r['dirty']:<6} {r['acceptance']:<12} {r['last_commit']}")
    return "\n".join(lines)


def render_html(repo_name: str, rows: list[dict[str, Any]], base: str) -> str:
    max_ahead = max((r["ahead"] for r in rows), default=1) or 1
    body_rows = []
    for r in rows:
        pct = min(100, int(round((r["ahead"] / max_ahead) * 100))) if r["ahead"] else 0
        badge_cls = "ok" if r["acceptance"] == "COMPLETE" else "warn"
        dirty_cls = "warn" if r["dirty"] else "ok"
        body_rows.append(
            f"<tr>"
            f"<td><code>{html.escape(r['branch'])}</code></td>"
            f"<td>+{r['ahead']} / -{r['behind']}"
            f"<div class='bar'><div class='fill' style='width:{pct}%'></div></div></td>"
            f"<td><span class='badge {dirty_cls}'>{r['dirty']}</span></td>"
            f"<td><span class='badge {badge_cls}'>{html.escape(r['acceptance'])}"
            f"{' (' + str(r['gaps']) + ')' if r['gaps'] else ''}</span></td>"
            f"<td>{html.escape(r['goal'] or '—')}</td>"
            f"<td class='mono'>{html.escape(r['last_commit'])}</td>"
            f"</tr>"
        )
    table_body = "\n".join(body_rows) or "<tr><td colspan='6'>No worktrees found.</td></tr>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Worktrees — {html.escape(repo_name)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 24px; background: #0f1115; color: #e6e8ee; }}
  h1 {{ font-size: 18px; margin: 0 0 6px; }}
  p {{ color: #9aa3b2; font-size: 13px; margin: 0 0 16px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid #242936; vertical-align: top; }}
  th {{ color: #9aa3b2; font-weight: 600; }}
  code, .mono {{ font-family: ui-monospace, monospace; font-size: 12px; }}
  .bar {{ width: 90px; height: 6px; background: #242936; border-radius: 3px; margin-top: 4px; overflow: hidden; }}
  .fill {{ height: 100%; background: #4f9cf9; }}
  .badge {{ padding: 2px 7px; border-radius: 10px; font-size: 11px; font-weight: 600; }}
  .ok {{ background: #143625; color: #6ee7a0; }}
  .warn {{ background: #3b2a14; color: #fbbf24; }}
</style>
</head>
<body>
<h1>{html.escape(repo_name)} — Worktree Status</h1>
<p>Compared against base branch <code>{html.escape(base)}</code> ({len(rows)} active worktrees).</p>
<table>
<thead><tr><th>Branch</th><th>Ahead / Behind</th><th>Dirty</th><th>Acceptance</th><th>Goal</th><th>Last Commit</th></tr></thead>
<tbody>
{table_body}
</tbody>
</table>
</body>
</html>
"""


def main() -> int:
    p = argparse.ArgumentParser(description="Manage git worktrees with minimal progress dashboard.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="Create a new git worktree on branch wt/<task>.")
    p_new.add_argument("task")
    p_new.add_argument("--repo-root", default=".")
    p_new.add_argument("--base", default=None)

    p_list = sub.add_parser("list", help="List worktrees and acceptance status.")
    p_list.add_argument("--repo-root", default=".")
    p_list.add_argument("--base", default=None)

    p_dash = sub.add_parser("dashboard", help="Render minimal HTML or text worktree tracker.")
    p_dash.add_argument("--repo-root", default=".")
    p_dash.add_argument("--base", default=None)
    p_dash.add_argument("--out", default="wt-status.html")
    p_dash.add_argument("--text", action="store_true")

    p_rm = sub.add_parser("remove", help="Remove a task worktree.")
    p_rm.add_argument("task")
    p_rm.add_argument("--repo-root", default=".")
    p_rm.add_argument("--force", action="store_true")

    args = p.parse_args()
    repo_root = _repo_root(args.repo_root)

    if args.cmd == "new":
        slug = _slug(args.task)
        base = args.base or _default_base(repo_root)
        branch = f"wt/{slug}"
        target = _worktree_base(repo_root) / slug
        target.parent.mkdir(parents=True, exist_ok=True)
        rc, out = _git(repo_root, ["worktree", "add", "-b", branch, str(target), base])
        if rc != 0:
            print(out, file=sys.stderr)
            return rc
        print(f"Created worktree: {target} (branch: {branch}, base: {base})")
        return 0

    if args.cmd == "list":
        base = args.base or _default_base(repo_root)
        rows = collect_status(repo_root, base_ref=base)
        print(render_text(rows, base))
        return 0

    if args.cmd == "dashboard":
        base = args.base or _default_base(repo_root)
        rows = collect_status(repo_root, base_ref=base)
        if args.text:
            print(render_text(rows, base))
            return 0
        out_path = Path(args.out).resolve()
        out_path.write_text(render_html(repo_root.name, rows, base), encoding="utf-8")
        print(f"Wrote dashboard: {out_path} ({len(rows)} worktrees)")
        return 0

    if args.cmd == "remove":
        slug = _slug(args.task)
        target = _worktree_base(repo_root) / slug
        cmd = ["worktree", "remove", str(target)]
        if args.force:
            cmd.insert(2, "--force")
        rc, out = _git(repo_root, cmd)
        if rc != 0:
            print(out, file=sys.stderr)
            return rc
        print(f"Removed worktree: {target}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
