"""Stop hook inner verification loop: SHA1 hash-gating, glob filtering, retry cap."""
from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import Any

from .checks import BUILTIN_REGISTRY, match_any_glob
from .config import get_root

_BYPASS_REASONS = {
    "USER_CANCELED",
    "ERROR",
    "MAX_TOKEN_BUDGET_EXCEEDED",
    "TERMINAL_CUSTOM_HOOK",
}

_CONTINUE_TAIL_LINES = 25  # what the agent sees on an auto-fix retry
_ESCALATE_MAX_LINES = 200  # per check, what the human sees inline; the full text goes to the report file

_SKIP_HASH_PARTS = {".git", "polyMesh", "postProcessing", "build", "__pycache__", ".venv"}


def _state_dir() -> Path:
    d = get_root() / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _git(repo_root: Path, args: list[str], timeout: int = 5) -> tuple[int, str]:
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return res.returncode, res.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _changed_files(repo_root: Path) -> list[str]:
    rc, out = _git(repo_root, ["status", "--porcelain", "-u"])
    if rc != 0:
        return []
    files: list[str] = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        entry = entry.strip('"')
        if entry:
            files.append(entry)
    return files


def _workspace_signature(repo_root: Path, changed: list[str]) -> str:
    h = hashlib.sha1()
    _, head = _git(repo_root, ["rev-parse", "HEAD"])
    h.update(head.strip().encode())
    _, diff = _git(repo_root, ["diff", "HEAD"])
    h.update(diff.encode("utf-8", errors="replace"))
    for rel in sorted(changed):
        parts = set(Path(rel).parts)
        if parts & _SKIP_HASH_PARTS or any(p.startswith("processor") for p in parts):
            continue
        p = repo_root / rel
        h.update(rel.encode("utf-8", errors="replace"))
        if p.is_file():
            try:
                st = p.stat()
                if st.st_size <= 524288:
                    h.update(p.read_bytes())
                else:
                    h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
            except OSError:
                pass
    return h.hexdigest()[:16]


def _tail(text: str, n: int) -> str:
    lines = text.splitlines()
    if len(lines) <= n:
        return text
    return f"... ({len(lines) - n} earlier lines omitted)\n" + "\n".join(lines[-n:])


def _write_escalation_report(repo_id: str, session_id: str, failures: list[tuple[str, str]]) -> Path | None:
    """Persist the untruncated failure output so nothing is lost, whatever the runtime displays."""
    d = _state_dir() / "escalations"
    stamp = time.strftime("%Y%m%dT%H%M%S")
    sid = hashlib.sha1((session_id or "default").encode()).hexdigest()[:8]
    path = d / f"{repo_id}-{stamp}-{sid}.log"
    body = "\n\n".join(f"--- {fid} ---\n{msg}" for fid, msg in failures)
    try:
        d.mkdir(parents=True, exist_ok=True)
        path.write_text(body + "\n", encoding="utf-8")
        return path
    except OSError:
        return None


def _load_retries() -> dict[str, int]:
    p = _state_dir() / "retries.json"
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_retries(data: dict[str, int]) -> None:
    p = _state_dir() / "retries.json"
    try:
        # Keep map bounded
        if len(data) > 200:
            keys = list(data.keys())[-100:]
            data = {k: data[k] for k in keys}
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def evaluate_stop(
    cfg: dict[str, Any],
    *,
    session_id: str,
    termination_reason: str = "",
    execution_num: int = 0,
) -> tuple[str, str, str]:
    """Return (outcome, rule_id, message) where outcome is allow|continue|escalate."""
    if termination_reason in _BYPASS_REASONS:
        return ("allow", "stop.bypass", "")

    repo_str = cfg.get("repo_root", "")
    if not repo_str:
        return ("allow", "stop.no-repo", "")
    repo_root = Path(repo_str)
    if not (repo_root / ".git").exists():
        return ("allow", "stop.not-git", "")

    repo_id = cfg["repo_id"]
    changed = _changed_files(repo_root)
    sig = _workspace_signature(repo_root, changed)
    last_green_file = _state_dir() / f"{repo_id}.last_green"

    if last_green_file.is_file():
        try:
            if last_green_file.read_text(encoding="utf-8").strip() == sig:
                return ("allow", "stop.unchanged", "")
        except OSError:
            pass

    if not changed:
        try:
            last_green_file.write_text(sig, encoding="utf-8")
        except OSError:
            pass
        return ("allow", "stop.clean", "")

    # Gather matching built-in checks and shell gates
    failures: list[tuple[str, str]] = []
    budget = float(cfg.get("stop_budget_seconds", 60))
    started = time.monotonic()

    for chk in cfg.get("builtin_checks", []):
        globs = chk.get("globs", [])
        matched = [f for f in changed if match_any_glob(f, globs)]
        if not matched:
            continue
        fn = BUILTIN_REGISTRY.get(chk.get("check", ""))
        if fn is None:
            continue
        errs = fn(repo_root, matched)
        if errs:
            failures.append((chk.get("id", chk["check"]), "\n".join(errs)))

    skipped_gates: list[str] = []
    for gate in cfg.get("gates", []):
        globs = gate.get("globs", [])
        matched = [f for f in changed if match_any_glob(f, globs)]
        if not matched:
            continue
        cmd = gate.get("command", "")
        if not cmd:
            continue
        elapsed = time.monotonic() - started
        if elapsed >= budget:
            skipped_gates.append(str(gate.get("name", "gate")))
            continue
        rem = max(5, int(min(gate.get("timeout", 45), budget - elapsed)))
        try:
            res = subprocess.run(
                cmd,
                shell=True,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=rem,
            )
            if res.returncode != 0:
                combined = ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
                failures.append((gate.get("name", "gate"), combined or f"exit status {res.returncode}"))
        except subprocess.TimeoutExpired:
            failures.append((gate.get("name", "gate"), f"timed out after {rem}s"))
        except OSError as exc:
            failures.append((gate.get("name", "gate"), str(exc)))

    retries_map = _load_retries()
    retry_key = f"{session_id or 'default'}:{repo_id}"
    max_retries = max(1, int(cfg.get("stop_max_retries", 2)))

    if not failures:
        if skipped_gates:
            # Never cache last_green when budget expired before running every matching gate.
            return (
                "allow",
                "stop.budget-exhausted",
                f"Stop budget ({int(budget)}s) exhausted; skipped gates: {', '.join(skipped_gates)}",
            )
        try:
            last_green_file.write_text(sig, encoding="utf-8")
        except OSError:
            pass
        if retry_key in retries_map:
            retries_map.pop(retry_key, None)
            _save_retries(retries_map)
        return ("allow", "stop.pass", "")

    current_retries = max(int(retries_map.get(retry_key, 0)), int(execution_num))
    failed_ids = ",".join(fid for fid, _ in failures)

    if current_retries < max_retries:
        retries_map[retry_key] = current_retries + 1
        _save_retries(retries_map)
        header = f"[Harnesium Stop Gate {current_retries + 1}/{max_retries}] Fix before finishing:"
        formatted = "\n\n".join(f"--- {fid} ---\n{_tail(msg, _CONTINUE_TAIL_LINES)}" for fid, msg in failures)
        return ("continue", failed_ids, f"{header}\n{formatted}")

    # Retry cap reached: clear counter and escalate back to the human with the failure output.
    retries_map.pop(retry_key, None)
    _save_retries(retries_map)
    report = _write_escalation_report(repo_id, session_id, failures)
    header = (
        f"[Harnesium Stop Gate ESCALATION] {len(failures)} check(s) still failing after "
        f"{max_retries} auto-fix attempt(s) in {cfg.get('repo_name', repo_root.name)}. "
        "The agent was allowed to stop; human review needed."
    )
    formatted = "\n\n".join(f"--- {fid} ---\n{_tail(msg, _ESCALATE_MAX_LINES)}" for fid, msg in failures)
    footer = f"\n\nFull output: {report}" if report else ""
    return ("escalate", failed_ids, f"{header}\n\n{formatted}{footer}")
