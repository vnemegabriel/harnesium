"""Unit tests for acceptance criteria, benchmarks, handoff, and worktree visualizer."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from bin.handoff import build_handoff
from bin.wt import collect_status, render_html, render_text
from engine.acceptance import add_source, evaluate_acceptance, load_sources, validate_acceptance
from engine.benchmark import run_benchmark_file


class TestHarnessV2Extensions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.old_src = os.environ.get("HARNESIUM_SOURCES_DB")

    def tearDown(self) -> None:
        if self.old_src is None:
            os.environ.pop("HARNESIUM_SOURCES_DB", None)
        else:
            os.environ["HARNESIUM_SOURCES_DB"] = self.old_src
        self._tmp.cleanup()

    def test_acceptance_incomplete_cites_sources(self) -> None:
        val = validate_acceptance({}, profiles=["base", "openfoam"])
        self.assertFalse(val["complete"])
        self.assertEqual(val["status"], "INCOMPLETE")
        self.assertTrue(val["suggested_sources"])
        cited_ids = {s["id"] for s in val["suggested_sources"]}
        self.assertTrue(cited_ids & {"asme-vv20-2009", "openfoam-v2412-guide", "roache-1998-gci"})

    def test_add_source_and_unknown_ref_rejected(self) -> None:
        db = self.root / "sources.json"
        db.write_text(json.dumps({"sources": []}), encoding="utf-8")
        os.environ["HARNESIUM_SOURCES_DB"] = str(db)
        add_source("custom-manual-1", "Lab SOP 1", ["cfd"], "Define explicit target before runs.")
        self.assertEqual(len(load_sources("cfd")), 1)

        bad = {
            "goal": "Check custom metric",
            "criteria": [
                {"name": "m", "metric": "x", "operator": "<=", "target": 1.0, "source_ref": "missing-id"}
            ],
            "budget": {"max_rounds": 2},
            "non_goals": ["none"],
        }
        val = validate_acceptance(bad, profiles=["cfd"])
        self.assertFalse(val["complete"])
        self.assertTrue(any("missing-id" in msg for msg in val["issues"]))

    def test_acceptance_sufficient_and_plateau(self) -> None:
        acc = {
            "goal": "Reach tolerance",
            "criteria": [
                {
                    "name": "err",
                    "metric": "custom_err",
                    "operator": "<=",
                    "target": 2.0,
                    "epsilon": 0.1,
                    "source_ref": "asme-vv20-2009",
                }
            ],
            "budget": {"max_rounds": 3},
            "non_goals": ["cosmetic formatting"],
        }
        ok = evaluate_acceptance(acc, {"custom_err": 1.5}, round_num=1)
        self.assertEqual(ok["verdict"], "SUFFICIENT")

        stalled = evaluate_acceptance(
            acc, {"custom_err": 3.05}, prev_measurements={"custom_err": 3.10}, round_num=2
        )
        self.assertEqual(stalled["verdict"], "PLATEAU")

    def test_benchmark_engineering_core_suite(self) -> None:
        suite = Path(__file__).resolve().parent.parent / "benchmarks" / "engineering-core.json"
        report = run_benchmark_file(suite)
        self.assertEqual(report["failed"], 0, msg=json.dumps(report, indent=2))
        self.assertEqual(report["total"], 4)

    def test_handoff_and_worktree_dashboard(self) -> None:
        repo = self.root / "sample-repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        (repo / "README.md").write_text("# Sample\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

        ho = build_handoff(repo, next_step="Define acceptance.json")
        self.assertIn("# Handoff: sample-repo", ho)
        self.assertIn("Acceptance: INCOMPLETE", ho)
        self.assertIn("Next step: Define acceptance.json", ho)

        rows = collect_status(repo, base_ref="main")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["branch"], "main")
        txt = render_text(rows, "main")
        self.assertIn("INCOMPLETE", txt)
        page = render_html("sample-repo", rows, "main")
        self.assertIn("sample-repo — Worktree Status", page)


if __name__ == "__main__":
    unittest.main()
