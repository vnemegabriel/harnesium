"""Fast sub-second deterministic Python checks for Harnesium Stop gates."""
from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_SKIP_SCHEMES = ("http://", "https://", "mailto:", "file://", "conversation://", "tel:", "#")


def match_glob(rel_path: str, pattern: str) -> bool:
    """Match POSIX relative path against glob, supporting **/ at root or nested."""
    rel = rel_path.replace(os.sep, "/").lstrip("./")
    pat = pattern.replace(os.sep, "/").lstrip("./")
    if fnmatch.fnmatch(rel, pat):
        return True
    if pat.startswith("**/"):
        if fnmatch.fnmatch(rel, pat[3:]):
            return True
    if "/**/" in pat:
        collapsed = pat.replace("/**/", "/")
        if fnmatch.fnmatch(rel, collapsed):
            return True
    return False


def match_any_glob(rel_path: str, globs: list[str]) -> bool:
    if not globs:
        return True
    return any(match_glob(rel_path, g) for g in globs)


def check_markdown_links(repo_root: Path, files: list[str]) -> list[str]:
    """Verify every relative Markdown link in changed .md files resolves on disk."""
    errors: list[str] = []
    for rel in files:
        if not rel.lower().endswith(".md"):
            continue
        full = repo_root / rel
        if not full.is_file():
            continue
        try:
            lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        in_fence = False
        for lineno, line in enumerate(lines, start=1):
            if _FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            cleaned = _INLINE_CODE_RE.sub("", line)
            for m in _MD_LINK_RE.finditer(cleaned):
                raw_target = m.group(1).strip("<>")
                if not raw_target or raw_target.startswith(_SKIP_SCHEMES):
                    continue
                target_no_anchor = raw_target.split("#", 1)[0].split("?", 1)[0]
                if not target_no_anchor:
                    continue
                decoded = unquote(target_no_anchor)
                resolved = (full.parent / decoded).resolve(strict=False)
                if not resolved.exists():
                    errors.append(f"{rel}:{lineno} broken relative link -> {raw_target}")
    return errors


def check_openfoam_hygiene(repo_root: Path, files: list[str]) -> list[str]:
    """Deterministic OpenFOAM checks: LC_ALL=C on awk, banner */, and FOAM FATAL logs."""
    errors: list[str] = []
    for rel in files:
        full = repo_root / rel
        if not full.is_file():
            continue
        name = full.name
        parts = set(Path(rel).parts)

        # 1. Shell scripts using awk without LC_ALL=C or LC_NUMERIC=C
        if rel.endswith(".sh"):
            try:
                text = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            has_locale = bool(re.search(r"\b(LC_ALL|LC_NUMERIC)=C\b", text))
            if not has_locale:
                for lineno, line in enumerate(text.splitlines(), start=1):
                    stripped = line.lstrip()
                    if stripped.startswith("#"):
                        continue
                    if re.search(r"(^|[;&|\s])awk\b", stripped):
                        errors.append(
                            f"{rel}:{lineno} uses awk without LC_ALL=C (decimal-comma locale trap)"
                        )
                        break

        # 2. OpenFOAM dictionary banner comment containing premature */
        if parts & {"system", "constant", "0.orig"} and not name.endswith((".py", ".sh", ".md", ".stl")):
            try:
                head_lines = full.read_text(encoding="utf-8", errors="replace").splitlines()[:20]
            except OSError:
                continue
            if head_lines and head_lines[0].lstrip().startswith("/*"):
                closed = False
                for lineno, line in enumerate(head_lines, start=1):
                    if "*/" in line:
                        after = line.split("*/", 1)[1].strip()
                        if not closed and after and not after.startswith("//"):
                            errors.append(
                                f"{rel}:{lineno} stray '*/' inside OpenFOAM header banner closes comment early"
                            )
                            break
                        closed = True

        # 3. Log files containing FOAM FATAL (runApplication returns exit 0 trap)
        if name.startswith("log."):
            try:
                # Read up to last 64 KB for speed
                size = full.stat().st_size
                with full.open("rb") as fh:
                    if size > 65536:
                        fh.seek(size - 65536)
                    tail = fh.read().decode("utf-8", errors="replace")
            except OSError:
                continue
            if "FOAM FATAL" in tail:
                errors.append(f"{rel} contains FOAM FATAL error (check log; runApplication exits 0)")

    return errors


def check_latex_unverified_tags(repo_root: Path, files: list[str]) -> list[str]:
    """Flag unverified [F] evidence marks in edited thesis LaTeX files."""
    errors: list[str] = []
    for rel in files:
        if not rel.endswith(".tex"):
            continue
        full = repo_root / rel
        if not full.is_file():
            continue
        try:
            lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, start=1):
            code = line.split("%", 1)[0]
            if "[F]" in code:
                errors.append(f"{rel}:{lineno} contains unverified [F] tag in LaTeX manuscript")
    return errors


BUILTIN_REGISTRY: dict[str, Callable[[Path, list[str]], list[str]]] = {
    "markdown_links": check_markdown_links,
    "openfoam_hygiene": check_openfoam_hygiene,
    "latex_unverified_tags": check_latex_unverified_tags,
}
