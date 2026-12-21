"""Generic benchmark runner driven by engine.acceptance ('good enough for now')."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from engine.acceptance import evaluate_acceptance


def run_benchmark_file(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data.get("cases", [])
    results: list[dict[str, Any]] = []
    passed = 0
    for case in cases:
        cid = str(case.get("id", "unknown"))
        profiles = list(case.get("profiles", ["base"]))
        acc = case.get("acceptance", {})
        meas = case.get("measurements", {})
        prev = case.get("prev_measurements")
        round_num = int(case.get("round", 1))
        expected = str(case.get("expected_verdict", "")).upper()

        ev = evaluate_acceptance(
            acc,
            measurements=meas,
            prev_measurements=prev,
            round_num=round_num,
            profiles=profiles,
        )
        ok = (ev["verdict"] == expected) if expected else True
        if ok:
            passed += 1
        results.append(
            {
                "id": cid,
                "expected": expected,
                "actual": ev["verdict"],
                "ok": ok,
                "reason": ev.get("reason", ""),
                "cited_sources": [s.get("id") for s in ev.get("suggested_sources", [])],
            }
        )
    return {
        "suite": str(data.get("suite", path.stem)),
        "total": len(cases),
        "passed": passed,
        "failed": len(cases) - passed,
        "results": results,
    }
