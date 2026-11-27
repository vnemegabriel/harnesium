"""Antigravity run_workflow template: parallel read-only audit across files or CFD cases.

Pass Args:
  {
    "targets": ["path/or/case1", "path/or/case2"],
    "criteria": "Exact verification checklist to audit each target against",
    "model": "flash"
  }
"""
import json

targets = args["targets"]
criteria = args["criteria"]
tier = args.get("model", "flash")

ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "string"},
        "status": {"type": "string", "enum": ["OK", "ISSUE"]},
        "findings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["target", "status", "findings"],
}

phase("Parallel Audit")
results = await parallel(
    targets,
    lambda t: agent(
        prompt=(
            f"Audit target: {t}\n"
            f"Criteria:\n{criteria}\n\n"
            "Inspect primary files/logs directly. Return status OK or ISSUE with concrete file:line evidence."
        ),
        schema=ITEM_SCHEMA,
        role=f"Audit {t}",
        type_name="research",
        model=tier,
    ),
)

issues = [r for r in results if r["status"] != "OK"]
log(f"Audited {len(results)} targets: {len(results) - len(issues)} OK, {len(issues)} ISSUE")
print(json.dumps({"total": len(results), "issues": issues}, indent=2))
