"""Generic acceptance-criteria ('good enough for now') schema, validator, and evaluator.

No task variables or metric names are hard-coded here. Every criterion is declared
by the user in .agents/acceptance.json (or inside .agents/harness.json under "acceptance").
When criteria are missing or vague, the validator reminds the user and cites relevant
sources/manuals from knowledge/sources.json.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.config import get_root

VALID_OPS = {"<=", "<", ">=", ">", "==", "!=", "within_pct"}


def sources_db_path() -> Path:
    env = os.environ.get("HARNESIUM_SOURCES_DB")
    return Path(env) if env else get_root() / "knowledge" / "sources.json"


def load_sources(domain: str | None = None) -> list[dict[str, Any]]:
    path = sources_db_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = data.get("sources", []) if isinstance(data, dict) else []
    if not domain:
        return [it for it in items if isinstance(it, dict)]
    dom = domain.lower()
    return [
        it
        for it in items
        if isinstance(it, dict) and dom in [str(d).lower() for d in it.get("domains", [])]
    ]


def add_source(
    source_id: str,
    title: str,
    domains: list[str],
    guidance: str,
) -> Path:
    path = sources_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    items = load_sources()
    existing_ids = {str(it.get("id")) for it in items}
    entry = {
        "id": source_id,
        "title": title,
        "domains": domains,
        "guidance": guidance,
    }
    if source_id in existing_ids:
        items = [entry if str(it.get("id")) == source_id else it for it in items]
    else:
        items.append(entry)
    path.write_text(json.dumps({"sources": items}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def suggest_sources(profiles: list[str], limit: int = 3) -> list[dict[str, Any]]:
    all_sources = load_sources()
    wanted = {p.lower() for p in profiles} or {"base"}
    scored: list[tuple[int, dict[str, Any]]] = []
    for src in all_sources:
        doms = {str(d).lower() for d in src.get("domains", [])}
        overlap = len(doms & wanted)
        if overlap > 0:
            scored.append((overlap, src))
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("id", ""))))
    if not scored:
        return all_sources[:limit]
    return [s for _, s in scored[:limit]]


def load_acceptance(repo_root: Path | None, custom_path: Path | None = None) -> dict[str, Any]:
    if custom_path is not None and custom_path.is_file():
        try:
            data = json.loads(custom_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    if repo_root is None:
        return {}
    standalone = repo_root / ".agents" / "acceptance.json"
    if standalone.is_file():
        try:
            data = json.loads(standalone.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    harness = repo_root / ".agents" / "harness.json"
    if harness.is_file():
        try:
            data = json.loads(harness.read_text(encoding="utf-8"))
            acc = data.get("acceptance")
            return acc if isinstance(acc, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def validate_acceptance(
    acc: dict[str, Any],
    profiles: list[str] | None = None,
) -> dict[str, Any]:
    """Return completeness status, missing fields, and cited source suggestions."""
    known_ids = {str(s.get("id")) for s in load_sources()}
    issues: list[str] = []

    if not acc:
        issues.append("No acceptance contract defined (.agents/acceptance.json).")
    else:
        if not str(acc.get("goal", "")).strip():
            issues.append("Missing 'goal' (what decision this work supports).")
        criteria = acc.get("criteria")
        if not isinstance(criteria, list) or not criteria:
            issues.append("Missing 'criteria' list (define at least one measurable stop condition).")
        else:
            for idx, c in enumerate(criteria, start=1):
                if not isinstance(c, dict):
                    issues.append(f"Criterion #{idx} is not an object.")
                    continue
                label = str(c.get("name") or f"#{idx}")
                for key in ("metric", "operator", "target"):
                    if key not in c or c[key] in (None, ""):
                        issues.append(f"Criterion '{label}' missing '{key}'.")
                op = str(c.get("operator", ""))
                if op and op not in VALID_OPS:
                    issues.append(f"Criterion '{label}' has invalid operator '{op}' (allowed: {sorted(VALID_OPS)}).")
                src_ref = str(c.get("source_ref", "")).strip()
                if not src_ref:
                    issues.append(f"Criterion '{label}' missing 'source_ref' (cite a standard, manual, or decision).")
                elif known_ids and src_ref not in known_ids:
                    issues.append(f"Criterion '{label}' cites unknown source_ref '{src_ref}' (add it to knowledge/sources.json).")
        budget = acc.get("budget")
        if not isinstance(budget, dict) or not budget.get("max_rounds"):
            issues.append("Missing 'budget.max_rounds' (caps runaway optimization).")
        non_goals = acc.get("non_goals")
        if not isinstance(non_goals, list) or not non_goals:
            issues.append("Missing 'non_goals' list (state what NOT to optimize right now).")

    suggested = suggest_sources(profiles or ["base"], limit=3)
    return {
        "complete": len(issues) == 0,
        "status": "COMPLETE" if not issues else "INCOMPLETE",
        "issues": issues,
        "suggested_sources": suggested,
    }


def _passes(actual: float, op: str, target: Any) -> bool:
    if op == "<=":
        return actual <= float(target)
    if op == "<":
        return actual < float(target)
    if op == ">=":
        return actual >= float(target)
    if op == ">":
        return actual > float(target)
    if op == "==":
        return actual == float(target)
    if op == "!=":
        return actual != float(target)
    if op == "within_pct":
        # target format: {"ref": 1.0, "pct": 5.0}
        ref = float(target["ref"])
        pct = float(target["pct"])
        if ref == 0.0:
            return actual == 0.0
        return abs(actual - ref) / abs(ref) * 100.0 <= pct
    return False


def evaluate_acceptance(
    acc: dict[str, Any],
    measurements: dict[str, float],
    prev_measurements: dict[str, float] | None = None,
    round_num: int = 1,
    profiles: list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate measurements against declared criteria -> SUFFICIENT | PLATEAU | CONTINUE | INCOMPLETE | FAIL."""
    validation = validate_acceptance(acc, profiles=profiles)
    if not validation["complete"]:
        return {
            "verdict": "INCOMPLETE",
            "reason": "Acceptance criteria are incomplete; define them before optimizing.",
            "issues": validation["issues"],
            "suggested_sources": validation["suggested_sources"],
            "results": [],
        }

    results: list[dict[str, Any]] = []
    all_pass = True
    any_missing = False
    plateau_hits = 0
    epsilon_checks = 0

    for c in acc["criteria"]:
        metric = str(c["metric"])
        op = str(c["operator"])
        target = c["target"]
        hard = bool(c.get("hard", True))
        if metric not in measurements:
            any_missing = True
            all_pass = False
            results.append({"name": c.get("name", metric), "metric": metric, "status": "MISSING"})
            continue
        actual = float(measurements[metric])
        passed = _passes(actual, op, target)
        if not passed:
            all_pass = False
        delta = None
        if prev_measurements and metric in prev_measurements:
            delta = actual - float(prev_measurements[metric])
            eps = c.get("epsilon")
            if eps is not None:
                epsilon_checks += 1
                if abs(delta) <= float(eps):
                    plateau_hits += 1
        results.append(
            {
                "name": c.get("name", metric),
                "metric": metric,
                "actual": actual,
                "operator": op,
                "target": target,
                "unit": c.get("unit", ""),
                "hard": hard,
                "passed": passed,
                "delta": delta,
                "source_ref": c.get("source_ref", ""),
            }
        )

    max_rounds = int(acc["budget"]["max_rounds"])
    if all_pass and not any_missing:
        return {
            "verdict": "SUFFICIENT",
            "reason": "All declared acceptance criteria passed. Stop optimizing (good enough for now).",
            "results": results,
        }
    if any_missing:
        return {
            "verdict": "FAIL" if round_num >= max_rounds else "CONTINUE",
            "reason": "One or more declared metrics were not measured.",
            "results": results,
        }
    if epsilon_checks > 0 and plateau_hits == epsilon_checks:
        return {
            "verdict": "PLATEAU",
            "reason": "All tracked metrics stalled within declared epsilon. Escalate to user.",
            "results": results,
        }
    if round_num >= max_rounds:
        return {
            "verdict": "FAIL",
            "reason": f"Budget exhausted ({round_num}/{max_rounds} rounds) without meeting all targets.",
            "results": results,
        }
    return {
        "verdict": "CONTINUE",
        "reason": f"Round {round_num}/{max_rounds}: targets not yet met; continue refining.",
        "results": results,
    }
