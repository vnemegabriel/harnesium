#!/usr/bin/env python3
"""CLI for generic acceptance criteria ('good enough for now') and source knowledge base."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.acceptance import (
    add_source,
    evaluate_acceptance,
    load_acceptance,
    load_sources,
    validate_acceptance,
)
from engine.config import load_config


def _template_contract(goal: str) -> dict:
    return {
        "goal": goal or "",
        "criteria": [
            {
                "name": "",
                "metric": "",
                "operator": "<=",
                "target": None,
                "unit": "",
                "epsilon": None,
                "source_ref": "",
                "hard": True,
            }
        ],
        "budget": {"max_rounds": 3, "max_wall_minutes": 30},
        "non_goals": [],
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Manage acceptance criteria and cited source manuals.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Write an empty .agents/acceptance.json template to fill in.")
    p_init.add_argument("--repo-root", default=".")
    p_init.add_argument("--goal", default="")
    p_init.add_argument("--force", action="store_true")

    p_chk = sub.add_parser("check", help="Validate acceptance contract and cite sources if incomplete.")
    p_chk.add_argument("--repo-root", default=".")
    p_chk.add_argument("--file", default=None)

    p_eval = sub.add_parser("evaluate", help="Evaluate a JSON measurement file against criteria.")
    p_eval.add_argument("--repo-root", default=".")
    p_eval.add_argument("--file", default=None)
    p_eval.add_argument("--metrics", required=True, help="JSON file or inline JSON dict of metric->value.")
    p_eval.add_argument("--prev-metrics", default=None)
    p_eval.add_argument("--round", type=int, default=1)

    p_src = sub.add_parser("sources", help="List sources/manuals in knowledge/sources.json.")
    p_src.add_argument("--domain", default=None)

    p_add = sub.add_parser("add-source", help="Add or update a source/manual in knowledge/sources.json.")
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--domains", required=True, help="Comma-separated domains (e.g. openfoam,cfd).")
    p_add.add_argument("--guidance", required=True)

    args = p.parse_args()

    if args.cmd == "init":
        root = Path(args.repo_root).resolve()
        out = root / ".agents" / "acceptance.json"
        if out.exists() and not args.force:
            print(f"Already exists: {out} (use --force to overwrite)")
            return 1
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(_template_contract(args.goal), indent=2) + "\n", encoding="utf-8")
        print(f"Created template: {out}")
        print("Fill in goal, criteria (metric/operator/target/source_ref), budget, and non_goals before running.")
        return 0

    if args.cmd == "check":
        root = Path(args.repo_root).resolve()
        cfg = load_config(str(root))
        acc = load_acceptance(root, Path(args.file) if args.file else None)
        res = validate_acceptance(acc, profiles=cfg.get("profiles", ["base"]))
        print(f"STATUS: {res['status']}")
        if res["issues"]:
            print("Missing / unclear criteria:")
            for issue in res["issues"]:
                print(f"  - {issue}")
            print("Suggested sources to ground your criteria:")
            for src in res["suggested_sources"]:
                print(f"  [{src['id']}] {src['title']}")
                print(f"    -> {src['guidance']}")
            return 2
        print("All required acceptance fields are defined.")
        return 0

    if args.cmd == "evaluate":
        root = Path(args.repo_root).resolve()
        cfg = load_config(str(root))
        acc = load_acceptance(root, Path(args.file) if args.file else None)
        m_path = Path(args.metrics)
        meas = json.loads(m_path.read_text(encoding="utf-8") if m_path.is_file() else args.metrics)
        prev = None
        if args.prev_metrics:
            pm = Path(args.prev_metrics)
            prev = json.loads(pm.read_text(encoding="utf-8") if pm.is_file() else args.prev_metrics)
        out = evaluate_acceptance(
            acc,
            measurements=meas,
            prev_measurements=prev,
            round_num=args.round,
            profiles=cfg.get("profiles", ["base"]),
        )
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if out["verdict"] in ("SUFFICIENT", "PLATEAU") else 2

    if args.cmd == "sources":
        items = load_sources(domain=args.domain)
        if not items:
            print("No sources found.")
            return 0
        for s in items:
            doms = ",".join(s.get("domains", []))
            print(f"[{s['id']}] ({doms}) {s['title']}")
            print(f"  {s['guidance']}")
        return 0

    if args.cmd == "add-source":
        doms = [d.strip() for d in args.domains.split(",") if d.strip()]
        path = add_source(args.id, args.title, doms, args.guidance)
        print(f"Saved source '{args.id}' in {path}")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
