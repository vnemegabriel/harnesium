---
description: Reconcile docs/arch/ (architecture, changelog, ADRs) with code merged since the last review
---

Use the `archivist` subagent to run its full procedure from `docs/arch/METHODOLOGY.md`.
Scope hint from the user (may be empty): $ARGUMENTS

When it finishes, show its report and the output of `python3 tools/archcheck.py`.
Do not commit unless I ask.
