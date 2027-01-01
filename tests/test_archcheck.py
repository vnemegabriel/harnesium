"""Tests for tools/archcheck.py and the consistency of docs/arch/."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import archcheck  # noqa: E402


class TestArchcheck(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="archcheck_test_"))
        for d in ("engine", "bin", "workflows", "docs", "tools", "profiles", "examples", "tests"):
            src = ROOT / d
            if src.is_dir():
                shutil.copytree(src, self.tmp / d, ignore=shutil.ignore_patterns("__pycache__"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_repository_record_is_consistent(self) -> None:
        self.assertEqual(archcheck.check(ROOT), [])

    def test_copy_without_git_is_consistent(self) -> None:
        self.assertEqual(archcheck.check(self.tmp), [])

    def test_undocumented_module_is_reported(self) -> None:
        (self.tmp / "engine" / "newmod.py").write_text("", encoding="utf-8")
        self.assertIn("ARCHITECTURE.md: module `engine/newmod.py` is not documented", archcheck.check(self.tmp))

    def test_adr_gap_and_missing_index_row_are_reported(self) -> None:
        dec = self.tmp / "docs" / "arch" / "decisions"
        text = (dec / "0001-stdlib-only-python.md").read_text(encoding="utf-8")
        (dec / "0042-orphan.md").write_text(text.replace("ADR-0001", "ADR-0042"), encoding="utf-8")
        findings = archcheck.check(self.tmp)
        self.assertTrue(any("not contiguous" in f for f in findings), findings)
        self.assertTrue(any("ADR 0042 listed 0 times" in f for f in findings), findings)

    def test_unknown_supersede_reference_is_reported(self) -> None:
        p = self.tmp / "docs" / "arch" / "decisions" / "0008-fail-open-on-unknown-input.md"
        p.write_text(
            p.read_text(encoding="utf-8").replace(
                "Accepted (retroactive)", "Superseded by 0099", 1
            ),
            encoding="utf-8",
        )
        self.assertTrue(any("unknown ADR 0099" in f for f in archcheck.check(self.tmp)))


if __name__ == "__main__":
    unittest.main()
