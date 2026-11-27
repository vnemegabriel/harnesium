"""Antigravity run_workflow template: fresh-context Implementer -> Critic -> Deterministic Oracle loop.

Pass Args:
  {
    "spec": "Concise task specification and acceptance criteria",
    "oracle_cmd": "pytest -q",
    "max_rounds": 3,
    "ledger_path": "ledger.jsonl"
  }
"""
import datetime as dt
import json
import subprocess
from pathlib import Path

spec = args["spec"]
oracle_cmd = args["oracle_cmd"]
max_rounds = int(args.get("max_rounds", 3))
ledger_path = Path(args.get("ledger_path", "ledger.jsonl"))

IMPL_SCHEMA = {
    "type": "object",
    "properties": {
        "hypothesis": {"type": "string"},
        "files_changed": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["hypothesis", "files_changed", "summary"],
}

CRITIC_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "REJECT"]},
        "issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "issues"],
}

last_feedback = ""
final_verdict = "ESCALATE"

for rnd in range(1, max_rounds + 1):
    phase(f"Round {rnd}: Implement")
    impl = await agent(
        prompt=(
            f"Round {rnd}/{max_rounds}. Task spec:\n{spec}\n\n"
            f"Prior feedback / failing output:\n{last_feedback or '(initial round)'}\n\n"
            "Make ONE minimal, falsifiable edit to satisfy the spec. Report hypothesis and changed files."
        ),
        schema=IMPL_SCHEMA,
        role=f"Implementer r{rnd}",
    )

    phase(f"Round {rnd}: Critic")
    diff = subprocess.run(["git", "diff"], capture_output=True, text=True).stdout[:12000]
    critic = await agent(
        prompt=(
            f"Audit this git diff against the spec.\nSpec:\n{spec}\n\n"
            f"Hypothesis: {impl['hypothesis']}\n\nDiff:\n{diff or '(no unstaged diff)'}\n\n"
            "Reject if out-of-scope, unverified, or violating repo rules."
        ),
        schema=CRITIC_SCHEMA,
        role=f"Critic r{rnd}",
        model="pro",
    )

    phase(f"Round {rnd}: Deterministic Oracle")
    res = subprocess.run(oracle_cmd, shell=True, capture_output=True, text=True)
    oracle_tail = "\n".join(((res.stdout or "") + "\n" + (res.stderr or "")).splitlines()[-25:])

    verdict = "ACCEPT" if (critic["verdict"] == "PASS" and res.returncode == 0) else "REJECT"
    row = {
        "ts": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "round": rnd,
        "hypothesis": impl["hypothesis"],
        "files": impl["files_changed"],
        "critic": critic["verdict"],
        "oracle_cmd": oracle_cmd,
        "oracle_rc": res.returncode,
        "verdict": verdict,
    }
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    log(f"Round {rnd}: critic={critic['verdict']} oracle_rc={res.returncode} verdict={verdict}")
    if verdict == "ACCEPT":
        final_verdict = "ACCEPT"
        break

    last_feedback = f"Critic issues: {critic['issues']}\nOracle (rc={res.returncode}):\n{oracle_tail}"

print(json.dumps({"final_verdict": final_verdict, "ledger": str(ledger_path)}, indent=2))
