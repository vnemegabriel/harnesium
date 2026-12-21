"""Persistent Markdown memory store and read-only cross-chat search."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRUTH_FILES = ("AGENTS.md", "DECISIONES.md", "TASKS.md", "STATUS.md", "PENDING.md")


def memory_root() -> Path:
    env = os.environ.get("HARNESIUM_MEMORY_DIR")
    return Path(env) if env else Path.home() / ".gemini" / "config" / "memory"


def antigravity_db_path() -> Path:
    env = os.environ.get("HARNESIUM_ANTIGRAVITY_DB")
    return Path(env) if env else Path.home() / ".gemini" / "antigravity" / "conversation_summaries.db"


def claude_projects_dir() -> Path:
    env = os.environ.get("HARNESIUM_CLAUDE_PROJECTS_DIR")
    return Path(env) if env else Path.home() / ".claude" / "projects"


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, parts[2].lstrip("\n")


def _iter_memory_files(repo_name: str | None = None, include_global: bool = True) -> list[tuple[str, Path]]:
    root = memory_root()
    out: list[tuple[str, Path]] = []
    if include_global and (root / "global").is_dir():
        for p in sorted((root / "global").glob("*.md")):
            out.append(("global", p))
    projects_dir = root / "projects"
    if not projects_dir.is_dir():
        return out
    if repo_name:
        target = projects_dir / repo_name
        if target.is_dir():
            for p in sorted(target.glob("*.md")):
                out.append((repo_name, p))
    else:
        for d in sorted(projects_dir.iterdir()):
            if not d.is_dir():
                continue
            for p in sorted(d.glob("*.md")):
                out.append((d.name, p))
    return out


def list_memories(repo_name: str | None = None, include_global: bool = True) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for scope, path in _iter_memory_files(repo_name=repo_name, include_global=include_global):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            mtime = path.stat().st_mtime
        except OSError:
            continue
        meta, body = _parse_frontmatter(text)
        desc = meta.get("description") or next(
            (ln.strip() for ln in body.splitlines() if ln.strip()),
            "",
        )
        items.append(
            {
                "scope": scope,
                "name": meta.get("name", path.stem),
                "description": desc[:140],
                "path": str(path),
                "mtime": mtime,
            }
        )
    return items


def search_memories(query: str, repo_name: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    terms = [t.lower() for t in re.findall(r"\w+", query) if t]
    if not terms:
        return []
    hits: list[dict[str, Any]] = []
    for scope, path in _iter_memory_files(repo_name=repo_name, include_global=True):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = text.lower()
        score = sum(low.count(t) for t in terms)
        if score <= 0:
            continue
        snippet = ""
        for ln in text.splitlines():
            if any(t in ln.lower() for t in terms):
                snippet = ln.strip()[:160]
                break
        hits.append(
            {
                "scope": scope,
                "name": path.stem,
                "score": score,
                "snippet": snippet,
                "path": str(path),
            }
        )
    hits.sort(key=lambda r: (-r["score"], r["name"]))
    return hits[:limit]


def add_memory(scope: str, name: str, text: str, description: str = "") -> Path:
    root = memory_root()
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-") or "note"
    if scope == "global":
        target_dir = root / "global"
    elif scope.startswith("project:"):
        target_dir = root / "projects" / scope.split(":", 1)[1]
    else:
        target_dir = root / "projects" / scope
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{slug}.md"
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    desc = (description or text.splitlines()[0] if text.strip() else slug)[:140].replace('"', "'")
    doc = (
        f"---\n"
        f"name: {slug}\n"
        f'description: "{desc}"\n'
        f"updated: {today}\n"
        f"---\n\n"
        f"{text.rstrip()}\n"
    )
    path.write_text(doc, encoding="utf-8")
    return path


def stale_memories(repo_root: Path, repo_name: str | None = None) -> list[dict[str, Any]]:
    name = repo_name or repo_root.name
    truth_mtimes: list[tuple[str, float]] = []
    for rel in TRUTH_FILES:
        p = repo_root / rel
        if p.is_file():
            try:
                truth_mtimes.append((rel, p.stat().st_mtime))
            except OSError:
                pass
    if not truth_mtimes:
        return []
    newest_name, newest_mtime = max(truth_mtimes, key=lambda x: x[1])
    stale: list[dict[str, Any]] = []
    for item in list_memories(repo_name=name, include_global=False):
        if item["mtime"] < newest_mtime:
            stale.append(
                {
                    "name": item["name"],
                    "path": item["path"],
                    "newer_truth_file": newest_name,
                    "age_days": round((newest_mtime - item["mtime"]) / 86400.0, 1),
                }
            )
    return stale


def _connect_ro(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
    except sqlite3.Error:
        return None


def recent_antigravity_chats(
    workspace_path: str | Path | None = None,
    limit: int = 5,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    con = _connect_ro(db_path or antigravity_db_path())
    if con is None:
        return []
    try:
        ws_filter = str(workspace_path) if workspace_path else ""
        if ws_filter:
            sql = (
                "SELECT conversation_id, title, preview, last_modified_time, workspace_uris, step_count "
                "FROM conversation_summaries "
                "WHERE workspace_uris LIKE ? "
                "ORDER BY last_modified_time DESC LIMIT ?"
            )
            rows = con.execute(sql, (f"%{ws_filter}%", limit)).fetchall()
        else:
            sql = (
                "SELECT conversation_id, title, preview, last_modified_time, workspace_uris, step_count "
                "FROM conversation_summaries "
                "ORDER BY last_modified_time DESC LIMIT ?"
            )
            rows = con.execute(sql, (limit,)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    return [
        {
            "source": "antigravity",
            "id": r[0],
            "link": f"conversation://{r[0]}",
            "title": (r[1] or r[2] or "(untitled)").strip(),
            "date": str(r[3])[:10],
            "workspace_uris": r[4],
            "steps": r[5],
        }
        for r in rows
    ]


def _fts_query(raw: str) -> str:
    tokens = re.findall(r"[\w.-]+", raw)
    return " ".join(f'"{t}"' for t in tokens if t)


def search_antigravity_chats(
    query: str,
    limit: int = 10,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    fts = _fts_query(query)
    if not fts:
        return []
    con = _connect_ro(db_path or antigravity_db_path())
    if con is None:
        return []
    try:
        sql = (
            "SELECT conversation_id, title, last_modified_time, "
            "snippet(conversations_fts, -1, '[', ']', '...', 18) "
            "FROM conversations_fts "
            "WHERE conversations_fts MATCH ? "
            "ORDER BY bm25(conversations_fts) "
            "LIMIT ?"
        )
        rows = con.execute(sql, (fts, limit * 2)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    seen: set[str] = set()
    results: list[dict[str, Any]] = []
    for cid, title, ts, snip in rows:
        if cid in seen:
            continue
        seen.add(cid)
        results.append(
            {
                "source": "antigravity",
                "id": cid,
                "link": f"conversation://{cid}",
                "title": (title or "(untitled)").strip(),
                "date": str(ts)[:10],
                "snippet": " ".join(str(snip).split())[:200],
            }
        )
        if len(results) >= limit:
            break
    return results


def _extract_claude_text(obj: dict[str, Any]) -> str:
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        return " ".join(parts)
    return ""


def search_claude_sessions(
    query: str,
    limit: int = 10,
    projects_dir: Path | None = None,
) -> list[dict[str, Any]]:
    terms = [t.lower() for t in re.findall(r"\w+", query) if t]
    if not terms:
        return []
    base = projects_dir or claude_projects_dir()
    if not base.is_dir():
        return []

    files = sorted(base.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    results: list[dict[str, Any]] = []
    for fp in files:
        score = 0
        snippet = ""
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("type") not in ("user", "assistant"):
                        continue
                    text = _extract_claude_text(obj)
                    if not text:
                        continue
                    low = text.lower()
                    hits = sum(low.count(t) for t in terms)
                    if hits:
                        score += hits
                        if not snippet:
                            snippet = " ".join(text.split())[:200]
        except OSError:
            continue
        if score > 0:
            date = datetime.fromtimestamp(fp.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
            results.append(
                {
                    "source": "claude",
                    "id": fp.stem,
                    "link": str(fp),
                    "title": fp.parent.name,
                    "date": date,
                    "score": score,
                    "snippet": snippet,
                }
            )
    results.sort(key=lambda r: (-r["score"], r["date"]))
    return results[:limit]
