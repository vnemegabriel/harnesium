#!/usr/bin/env python3
"""CLI to run engineering acceptance benchmarks (depends on engine/acceptance.py)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.benchmark import run_benchmark_file


def main() -> int:
    p = argparse.ArgumentParser(description="Run JSON benchmark suites against acceptance criteria.")
    p.add_argument(
        "suite",
        nargs="?",
        default=str(ROOT / "benchmarks" / "engineering-core.json"),
        help="Path to benchmark JSON suite.",
    )
    p.add_argument("--json", action="store_true", dest="as_json")
    args = p.parse_args()

    path = Path(args.suite)
    if not path.is_file():
        print(f"Suite not found: {path}", file=sys.stderr)
        return 1

    report = run_benchmark_file(path)
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Suite: {report['suite']} ({report['passed']}/{report['total']} passed)")
        for r in report["results"]:
            mark = "PASS" if r["ok"] else "FAIL"
            extra = f" cited={r['cited_sources']}" if r["cited_sources"] else ""
            print(f"  [{mark}] {r['id']}: expected={r['expected']} actual={r['actual']}{extra}")
    return 0 if report["failed"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
