#!/usr/bin/env python3
"""Structural consistency check for the Harnesium architecture record (docs/arch/).

Stdlib only. Exit 0 when consistent, 1 with one finding per line otherwise.
Rules are defined in docs/arch/METHODOLOGY.md section 8.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

CODE_DIRS = ("engine", "bin", "workflows")
VALID_STATUS = re.compile(
    r"^(Proposed|Accepted|Accepted \(retroactive\)|Deprecated|Superseded by \d{4})$"
)
REQUIRED_SECTIONS = ("## Context", "## Decision", "## Consequences")
ADR_NAME = re.compile(r"^(\d{4})-[a-z0-9-]+\.md$")


def check(root: Path) -> list[str]:
    findings: list[str] = []
    arch_dir = root / "docs" / "arch"
    arch_md = arch_dir / "ARCHITECTURE.md"
    if not arch_md.is_file():
        return [f"missing {arch_md.relative_to(root)}"]
    arch_text = arch_md.read_text(encoding="utf-8")

    # 1. Every code module is documented.
    for d in CODE_DIRS:
        for py in sorted((root / d).glob("*.py")):
            rel = py.relative_to(root).as_posix()
            if f"`{rel}`" not in arch_text:
                findings.append(f"ARCHITECTURE.md: module `{rel}` is not documented")

    # 2. Every path in the module map exists.
    map_match = re.search(r"## 2\. Module map\n(.*?)\n## ", arch_text, re.S)
    if not map_match:
        findings.append("ARCHITECTURE.md: section '## 2. Module map' not found")
    else:
        for rel in re.findall(r"^\|\s*`([^`]+)`\s*\|", map_match.group(1), re.M):
            if not (root / rel).exists():
                findings.append(f"ARCHITECTURE.md: module map lists missing path `{rel}`")

    # 3. ADR files are well formed and contiguous.
    dec_dir = arch_dir / "decisions"
    adrs: dict[str, Path] = {}
    for p in sorted(dec_dir.glob("*.md")):
        if p.name == "README.md":
            continue
        m = ADR_NAME.match(p.name)
        if not m:
            findings.append(f"decisions/{p.name}: filename must be NNNN-kebab-title.md")
            continue
        if m.group(1) == "0000":
            continue
        if m.group(1) in adrs:
            findings.append(f"decisions/{p.name}: duplicate ADR number {m.group(1)}")
        adrs[m.group(1)] = p

    nums = sorted(int(n) for n in adrs)
    if nums and nums != list(range(1, nums[-1] + 1)):
        findings.append(f"decisions/: ADR numbers are not contiguous from 0001: {nums}")

    for num, p in adrs.items():
        text = p.read_text(encoding="utf-8")
        if not text.startswith(f"# ADR-{num}:"):
            findings.append(f"decisions/{p.name}: title must start with '# ADR-{num}:'")
        status = re.search(r"^- \*\*Status:\*\* (.+)$", text, re.M)
        if not status or not VALID_STATUS.match(status.group(1).strip()):
            findings.append(f"decisions/{p.name}: missing or invalid Status line")
        if not re.search(r"^- \*\*Date:\*\* \d{4}-\d{2}-\d{2}$", text, re.M):
            findings.append(f"decisions/{p.name}: missing or invalid Date line")
        for sec in REQUIRED_SECTIONS:
            if not re.search(rf"^{re.escape(sec)}\b", text, re.M):
                findings.append(f"decisions/{p.name}: missing section '{sec}'")
        for ref in re.findall(r"(?:Superseded by|\*\*Supersedes:\*\*) (\d{4})", text):
            if ref not in adrs:
                findings.append(f"decisions/{p.name}: references unknown ADR {ref}")

    # 4. Index lists every ADR exactly once.
    index = dec_dir / "README.md"
    if not index.is_file():
        findings.append("decisions/README.md: missing ADR index")
    else:
        idx_text = index.read_text(encoding="utf-8")
        for num, p in adrs.items():
            count = len(re.findall(rf"\]\({re.escape(p.name)}\)", idx_text))
            if count != 1:
                findings.append(f"decisions/README.md: ADR {num} listed {count} times (expected 1)")

    # 5. Changelog has an Unreleased section.
    changelog = arch_dir / "CHANGELOG.md"
    if not changelog.is_file() or "## [Unreleased]" not in changelog.read_text(encoding="utf-8"):
        findings.append("CHANGELOG.md: missing '## [Unreleased]' section")

    # 6. Cursor is a real commit.
    state = arch_dir / "state.json"
    try:
        sha = str(json.loads(state.read_text(encoding="utf-8")).get("last_reviewed_sha", ""))
    except (OSError, json.JSONDecodeError):
        sha = ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        findings.append("state.json: last_reviewed_sha must be a 40-hex commit SHA")
    elif (root / ".git").exists():
        res = subprocess.run(
            ["git", "-C", str(root), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
        )
        if res.returncode != 0:
            findings.append(f"state.json: last_reviewed_sha {sha[:12]} is not a commit in this repo")

    return findings


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parent.parent
    findings = check(root)
    for f in findings:
        print(f)
    if not findings:
        print("archcheck: OK")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
