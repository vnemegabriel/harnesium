"""Unit tests for persistent memory store and read-only cross-chat search."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from engine.memory import (
    add_memory,
    list_memories,
    recent_antigravity_chats,
    search_antigravity_chats,
    search_claude_sessions,
    search_memories,
    stale_memories,
)
from engine.session import build_session_summary


class TestMemoryAndChats(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.mem_dir = self.root / "memory"
        self.repo_dir = self.root / "demo-repo"
        self.repo_dir.mkdir(parents=True)
        self.db_path = self.root / "conversation_summaries.db"
        self.claude_dir = self.root / "claude_projects"
        self.old_env = {
            k: os.environ.get(k)
            for k in (
                "HARNESIUM_MEMORY_DIR",
                "HARNESIUM_ANTIGRAVITY_DB",
                "HARNESIUM_CLAUDE_PROJECTS_DIR",
            )
        }
        os.environ["HARNESIUM_MEMORY_DIR"] = str(self.mem_dir)
        os.environ["HARNESIUM_ANTIGRAVITY_DB"] = str(self.db_path)
        os.environ["HARNESIUM_CLAUDE_PROJECTS_DIR"] = str(self.claude_dir)
        self._init_mock_db()

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _init_mock_db(self) -> None:
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE conversation_summaries ("
            "conversation_id TEXT, title TEXT, preview TEXT, step_count INT, "
            "last_modified_time TEXT, workspace_uris TEXT)"
        )
        con.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
            (
                "abc-123",
                "Check viscous work patch",
                "Check viscous work patch",
                42,
                "2026-12-20 12:00:00+00:00",
                json.dumps([f"file://{self.repo_dir}"]),
            ),
        )
        con.execute(
            "CREATE VIRTUAL TABLE conversations_fts USING fts5("
            "conversation_id UNINDEXED, title, workspace, user_body, agent_body, last_modified_time UNINDEXED)"
        )
        con.execute(
            "INSERT INTO conversations_fts VALUES (?, ?, ?, ?, ?, ?)",
            (
                "abc-123",
                "Check viscous work patch",
                str(self.repo_dir),
                "compare rhoPimpleFoam viscous work on flat plate",
                "Wall temperature rose from 352 K to 451 K.",
                "2026-12-20 12:00:00+00:00",
            ),
        )
        con.commit()
        con.close()

    def test_memory_crud_and_stale(self) -> None:
        p = add_memory("project:demo-repo", "solver-note", "rhoPimpleFoam omits div(tau.U).")
        self.assertTrue(p.is_file())
        items = list_memories(repo_name="demo-repo", include_global=False)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "solver-note")

        hits = search_memories("viscous" if False else "rhoPimpleFoam", repo_name="demo-repo")
        self.assertEqual(len(hits), 1)

        # Make truth file newer than note
        truth = self.repo_dir / "DECISIONES.md"
        truth.write_text("# Decisions\n", encoding="utf-8")
        now = time.time()
        os.utime(p, (now - 86400 * 3, now - 86400 * 3))
        os.utime(truth, (now, now))
        stale = stale_memories(self.repo_dir, repo_name="demo-repo")
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["newer_truth_file"], "DECISIONES.md")

    def test_antigravity_recent_and_fts(self) -> None:
        rec = recent_antigravity_chats(workspace_path=str(self.repo_dir), limit=5)
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["link"], "conversation://abc-123")

        hits = search_antigravity_chats("rhoPimpleFoam viscous", limit=5)
        self.assertEqual(len(hits), 1)
        self.assertIn("[rhoPimpleFoam]", hits[0]["snippet"])

    def test_claude_session_search(self) -> None:
        proj = self.claude_dir / "-demo"
        proj.mkdir(parents=True)
        sess = proj / "sess-1.jsonl"
        sess.write_text(
            json.dumps({"type": "user", "message": {"content": "Check NACA 0012 Mach 1.2 mesh"}}) + "\n",
            encoding="utf-8",
        )
        hits = search_claude_sessions("NACA 0012", limit=5)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["source"], "claude")
        self.assertEqual(hits[0]["id"], "sess-1")

    def test_session_summary_includes_memory_and_chat(self) -> None:
        add_memory("project:demo-repo", "alpha-range", "Sweep runs at alpha 0 and 2 deg.")
        summary = build_session_summary(
            {"repo_root": str(self.repo_dir), "repo_name": "demo-repo", "profiles": ["base"]}
        )
        self.assertIn("[memory:demo-repo] alpha-range", summary)
        self.assertIn("[chat] 2026-12-20 Check viscous work patch (conversation://abc-123)", summary)


if __name__ == "__main__":
    unittest.main()
