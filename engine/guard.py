"""PreToolUse fail-loud guard evaluator (deny / force_ask / allow, zero overwrite)."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

_SSH_CMD_RE = re.compile(r"(^|[;&|\s])ssh\b")

_SSH_VALUE_FLAGS = {"-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o", "-p", "-Q", "-R", "-S", "-W", "-w"}

_REMOTE_MUTATION_RE = re.compile(
    r"(>>?|\brm\b|\bmv\b|\bcp\b|\bchmod\b|\bchown\b|\bmkdir\b|\btouch\b|\btee\b"
    r"|\bsed\s+-i|\bkill\b|\bpkill\b|\bkillall\b|\btmux\s+(new|kill|send-keys|rename)"
    r"|\bAllrun\b|\bAllmesh\b|\brun_sweep\.sh|\bsubmit\.sh|\bsbatch\b|\bscancel\b"
    r"|\brhoCentralFoam\b|\brhoPimpleFoam\b"
    r"|\bgit\s+(commit|push|reset|checkout|clean|pull|merge|rebase))"
)

_REMOTE_READONLY_START_RE = re.compile(
    r"^\s*(tmux\s+(ls|list-sessions|list-windows|capture-pane)|ls\b|cat\b|head\b|tail\b"
    r"|grep\b|egrep\b|rg\b|ps\b|pgrep\b|df\b|du\b|free\b|uptime\b|wc\b|stat\b|pwd\b"
    r"|date\b|hostname\b|squeue\b|sacct\b|find\b|echo\b|test\b|\[)"
)


def _resolve_target(raw_path: str, repo_root: str) -> Path:
    expanded = os.path.expanduser(raw_path)
    p = Path(expanded)
    if not p.is_absolute() and repo_root:
        p = Path(repo_root) / p
    return p.resolve(strict=False)


def _is_under(target: Path, prefix: Path) -> bool:
    t = str(target)
    p = str(prefix).rstrip(os.sep)
    return t == p or t.startswith(p + os.sep)


def _tokenize_shell(command: str) -> list[str]:
    """Tokenize a shell command while separating chaining operators (;, &&, ||, |)."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return command.split()


def _extract_all_ssh_invocations(command: str) -> list[tuple[str, str]]:
    """Extract all (host, remote_command) pairs from chained ssh invocations."""
    tokens = _tokenize_shell(command)
    separators = {"&&", "||", ";", "|"}
    invocations: list[tuple[str, str]] = []

    i = 0
    while i < len(tokens):
        if tokens[i] != "ssh":
            i += 1
            continue
        i += 1
        host = ""
        while i < len(tokens):
            tok = tokens[i]
            if tok in separators:
                break
            if tok in _SSH_VALUE_FLAGS:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            host = tok.split("@", 1)[-1]
            i += 1
            break

        remote_tokens: list[str] = []
        while i < len(tokens):
            tok = tokens[i]
            if tok in separators:
                break
            remote_tokens.append(tok)
            i += 1

        if host:
            invocations.append((host, " ".join(remote_tokens).strip()))

    return invocations


def _extract_ssh_target_and_remote(command: str) -> tuple[str, str]:
    """Extract (host, remote_command) from the first ssh invocation in a shell command."""
    invocations = _extract_all_ssh_invocations(command)
    return invocations[0] if invocations else ("", "")


def _is_readonly_remote(remote: str) -> bool:
    """Return True only when a remote SSH command is demonstrably read-only."""
    if not remote:
        return False
    if _REMOTE_MUTATION_RE.search(remote):
        return False
    segments = [seg.strip() for seg in re.split(r"\s*(?:&&|;|\|)\s*", remote) if seg.strip()]
    if not segments:
        return False
    return all(bool(_REMOTE_READONLY_START_RE.match(seg)) for seg in segments)


def _extract_write_path(args: dict[str, Any]) -> str:
    for key in ("TargetFile", "AbsolutePath", "Path", "file_path", "notebook_path", "path"):
        val = args.get(key)
        if val:
            return str(val)
    return ""


def _extract_write_content(args: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("CodeContent", "ReplacementContent", "Content", "Replacement", "content", "new_string"):
        val = args.get(key)
        if isinstance(val, str) and val:
            parts.append(val)

    # Antigravity multi_replace_file_content chunks
    chunks = args.get("ReplacementChunks")
    if isinstance(chunks, list):
        for chunk in chunks:
            if isinstance(chunk, dict):
                rep = chunk.get("ReplacementContent")
                if isinstance(rep, str) and rep:
                    parts.append(rep)

    # Claude Code MultiEdit edits
    edits = args.get("edits")
    if isinstance(edits, list):
        for edit in edits:
            if isinstance(edit, dict):
                ns = edit.get("new_string")
                if isinstance(ns, str) and ns:
                    parts.append(ns)

    return "\n".join(parts)


def evaluate_pre_tool(
    action: str,
    args: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[str, str, str]:
    """Return (decision, rule_id, reason) where decision is allow|deny|force_ask."""
    repo_root = cfg.get("repo_root", "")

    if action == "write":
        raw_path = _extract_write_path(args)
        content = _extract_write_content(args)
        if raw_path:
            target = _resolve_target(raw_path, repo_root)
            for ro in cfg.get("read_only", []):
                ro_path = _resolve_target(str(ro), repo_root)
                if _is_under(target, ro_path):
                    return (
                        "deny",
                        "repo.read_only",
                        f"[read_only] Writing to protected path '{ro}' is blocked ({target}).",
                    )

        if cfg.get("clean_room_enabled"):
            patterns = cfg.get("clean_room_deny_regex", [])
            haystack = f"{raw_path}\n{content}"
            for pat in patterns:
                try:
                    m = re.search(pat, haystack, flags=re.IGNORECASE)
                except re.error:
                    continue
                if m:
                    return (
                        "deny",
                        "clean-room.ip-boundary",
                        f"[clean-room] Matched restricted IP boundary term ({m.group(0)!r}) in {cfg.get('repo_name')}.",
                    )

        return ("allow", "", "")

    if action == "shell":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if not cmd.strip():
            return ("allow", "", "")

        for rule in cfg.get("deny_shell", []):
            pat = rule.get("pattern", "")
            if pat and re.search(pat, cmd):
                rid = rule.get("id", "guard.deny")
                reason = rule.get("reason", "Command blocked by Harnesium policy.")
                return ("deny", rid, f"[{rid}] {reason}")

        if cfg.get("hpc_ssh_guard") and _SSH_CMD_RE.search(cmd):
            configured_hosts = [str(h) for h in cfg.get("hpc_hosts", []) if str(h).strip()]
            for host, remote in _extract_all_ssh_invocations(cmd):
                host_matches = bool(host) and (not configured_hosts or host in configured_hosts)
                if host_matches and not _is_readonly_remote(remote):
                    return (
                        "force_ask",
                        "hpc-ssh.remote-write",
                        f"[hpc-ssh.remote-write] Non-read-only SSH command to '{host}' requires explicit user approval.",
                    )

        for rule in cfg.get("force_ask_shell", []):
            pat = rule.get("pattern", "")
            if pat and re.search(pat, cmd):
                rid = rule.get("id", "guard.force_ask")
                reason = rule.get("reason", "Risky command requires confirmation.")
                return ("force_ask", rid, f"[{rid}] {reason}")

        return ("allow", "", "")

    return ("allow", "", "")
