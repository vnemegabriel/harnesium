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


def _extract_ssh_target_and_remote(command: str) -> tuple[str, str]:
    """Extract (host, remote_command) from the first ssh invocation in a shell command."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()

    idx = -1
    for i, tok in enumerate(tokens):
        if tok == "ssh":
            idx = i
            break
    if idx < 0:
        return "", ""

    i = idx + 1
    host = ""
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("&&", "||", ";", "|"):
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

    if not host:
        return "", ""

    remote_tokens: list[str] = []
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("&&", "||", ";", "|"):
            break
        remote_tokens.append(tok)
        i += 1

    return host, " ".join(remote_tokens).strip()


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


# --- Write-content extraction -------------------------------------------------
# Field names that carry text a write tool will put on disk, across runtimes:
#   Write/Antigravity write_file: content / Content
#   Edit: new_string; Antigravity edit_file: Replacement / ReplacementContent
#   MultiEdit: edits[].new_string
#   NotebookEdit: new_source
#   Antigravity multi-chunk edits: ReplacementChunks[].ReplacementContent
_CONTENT_KEYS = ("Content", "Replacement", "ReplacementContent", "content", "new_string", "new_source", "CodeContent")
_CONTENT_LIST_KEYS = ("edits", "ReplacementChunks")


def _collect_write_content(args: dict[str, Any]) -> list[str]:
    """Return every string a write/edit tool call would put on disk."""
    out: list[str] = []
    for key in _CONTENT_KEYS:
        val = args.get(key)
        if isinstance(val, str) and val:
            out.append(val)
    for key in _CONTENT_LIST_KEYS:
        items = args.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                out.extend(_collect_write_content(item))
            elif isinstance(item, str) and item:
                out.append(item)
    return out


def _read_only_hit(raw_path: str, cfg: dict[str, Any]) -> tuple[str, str, str] | None:
    repo_root = cfg.get("repo_root", "")
    target = _resolve_target(raw_path, repo_root)
    for ro in cfg.get("read_only", []):
        ro_path = _resolve_target(str(ro), repo_root)
        if _is_under(target, ro_path):
            return (
                "deny",
                "repo.read_only",
                f"[read_only] Writing to protected path '{ro}' is blocked ({target}).",
            )
    return None


def _clean_room_hit(haystack: str, cfg: dict[str, Any]) -> tuple[str, str, str] | None:
    if not cfg.get("clean_room_enabled"):
        return None
    for pat in cfg.get("clean_room_deny_regex", []):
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
    return None


# --- Shell write-target extraction ---------------------------------------------
# Best-effort static parse of the files a shell command writes. This catches the
# common, honest forms an agent uses (redirects, tee, sed -i, cp/mv/install,
# rm/touch/truncate, dd of=). It does NOT see through variable expansion, eval,
# command substitution, `cd` changing the working directory, or interpreters
# (python -c, perl -e, PowerShell). It is a mistake-catcher, not a sandbox.
_WRAPPERS = {"sudo", "env", "nohup", "time", "command", "builtin", "exec", "nice", "ionice", "stdbuf", "doas"}
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SAFE_SINKS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}


def _is_redirect(tok: str) -> bool:
    return bool(tok) and ">" in tok and set(tok) <= set("<>&|")


def _is_separator(tok: str) -> bool:
    return bool(tok) and set(tok) <= set(";&|()") and ">" not in tok


def _split_shell(command: str) -> list[str]:
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return command.split()


def _positional(args: list[str], value_flags: set[str] = frozenset()) -> list[str]:
    out: list[str] = []
    i = 0
    end_of_opts = False
    while i < len(args):
        a = args[i]
        if not end_of_opts and a == "--":
            end_of_opts = True
        elif not end_of_opts and a.startswith("-") and a != "-":
            if a in value_flags:
                i += 1
        else:
            out.append(a)
        i += 1
    return out


def _segment_targets(seg: list[str]) -> list[str]:
    i = 0
    while i < len(seg) and (_ASSIGN_RE.match(seg[i]) or os.path.basename(seg[i]) in _WRAPPERS):
        i += 1
    if i >= len(seg):
        return []
    name = os.path.basename(seg[i])
    rest = seg[i + 1:]

    if name == "tee":
        return _positional(rest)
    if name in ("sed", "gsed", "perl"):
        if not any(a == "-i" or a.startswith("-i") or a.startswith("--in-place") or (a.startswith("-") and not a.startswith("--") and "i" in a[1:]) for a in rest):
            return []
        has_script_flag = any(a in ("-e", "-f", "--expression", "--file") for a in rest)
        pos = _positional(rest, {"-e", "-f", "--expression", "--file", "-l"})
        return pos if has_script_flag else pos[1:]
    if name in ("cp", "mv", "install", "ln", "rsync", "scp"):
        for j, a in enumerate(rest):
            if a in ("-t", "--target-directory") and j + 1 < len(rest):
                dest = [rest[j + 1]]
                break
            if a.startswith("--target-directory="):
                dest = [a.split("=", 1)[1]]
                break
        else:
            pos = _positional(rest, {"-S", "--suffix", "-m", "--mode", "-o", "--owner", "-g", "--group"})
            dest = pos[-1:] if len(pos) >= 2 else []
            if name == "mv":
                # mv also removes its sources.
                return pos
        return dest
    if name in ("rm", "rmdir", "touch", "truncate", "mkdir", "shred", "unlink", "chmod", "chown"):
        pos = _positional(rest, {"-s", "--size", "-r", "--reference", "-m", "--mode"} if name in ("truncate", "mkdir", "touch") else set())
        if name in ("chmod", "chown"):
            pos = pos[1:]
        return pos
    if name == "dd":
        return [a[3:] for a in rest if a.startswith("of=")]
    return []


def shell_write_targets(command: str) -> list[str]:
    """Return file paths a shell command visibly writes, deletes, or moves."""
    tokens = _split_shell(command)
    targets: list[str] = []
    seg: list[str] = []

    def flush() -> None:
        if seg:
            targets.extend(_segment_targets(seg))
            seg.clear()

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _is_redirect(tok):
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            # Drop a preceding fd number (2>file) from the argv.
            if seg and seg[-1].isdigit():
                seg.pop()
            if ">&" in tok and (nxt.isdigit() or nxt == "-"):
                i += 2
                continue
            if nxt and nxt not in _SAFE_SINKS and not _is_redirect(nxt) and not _is_separator(nxt):
                targets.append(nxt)
            i += 2
            continue
        if _is_separator(tok):
            flush()
        else:
            seg.append(tok)
        i += 1
    flush()
    return [t for t in targets if t and t not in _SAFE_SINKS]


def evaluate_pre_tool(
    action: str,
    args: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[str, str, str]:
    """Return (decision, rule_id, reason) where decision is allow|deny|force_ask."""
    repo_root = cfg.get("repo_root", "")

    if action == "write":
        raw_path = (
            args.get("Path")
            or args.get("file_path")
            or args.get("notebook_path")
            or ""
        )
        content = "\n".join(_collect_write_content(args))
        if raw_path:
            hit = _read_only_hit(str(raw_path), cfg)
            if hit:
                return hit

        clean = _clean_room_hit(f"{raw_path}\n{content}", cfg)
        if clean:
            return clean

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

        write_targets = shell_write_targets(cmd)
        for tgt in write_targets:
            hit = _read_only_hit(tgt, cfg)
            if hit:
                return hit
        if write_targets:
            clean = _clean_room_hit(cmd, cfg)
            if clean:
                return clean

        if cfg.get("hpc_ssh_guard") and _SSH_CMD_RE.search(cmd):
            host, remote = _extract_ssh_target_and_remote(cmd)
            configured_hosts = [str(h) for h in cfg.get("hpc_hosts", []) if str(h).strip()]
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
