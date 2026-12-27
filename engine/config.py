"""Configuration resolution: global defaults, pre-project profiles, repo manifests."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

HARNESIUM_ROOT = Path(
    os.environ.get("HARNESIUM_ROOT", str(Path(__file__).resolve().parent.parent))
).resolve()


def get_root() -> Path:
    return Path(os.environ.get("HARNESIUM_ROOT", str(HARNESIUM_ROOT))).resolve()


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def resolve_repo_root(cwd: str | None) -> Path | None:
    if not cwd:
        return None
    start = Path(os.path.expanduser(cwd)).resolve()
    if start.is_file():
        start = start.parent
    if not start.exists():
        return None

    # Walk upward looking for explicit .agents/harness.json first
    for cur in (start, *start.parents):
        if (cur / ".agents" / "harness.json").is_file():
            return cur

    # Fallback to git repository root
    try:
        res = subprocess.run(
            ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            return Path(res.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass

    return start


def _find_local_repo_override(repo_root: Path | None, root: Path) -> dict[str, Any]:
    if repo_root is None:
        return {}
    mapping = _load_json(root / "local_repos.json")
    best_len = -1
    best_cfg: dict[str, Any] = {}
    repo_str = str(repo_root)
    for key, val in mapping.items():
        if key.startswith("_") or not isinstance(val, dict):
            continue
        norm = str(Path(os.path.expanduser(key)).resolve())
        if repo_str == norm or repo_str.startswith(norm + os.sep):
            if len(norm) > best_len:
                best_len = len(norm)
                best_cfg = val
    return best_cfg


def load_config(cwd: str | None) -> dict[str, Any]:
    root = get_root()
    repo_root = resolve_repo_root(cwd)
    repo_manifest: dict[str, Any] = {}
    manifest_source = "global-base"

    if repo_root is not None:
        manifest_path = repo_root / ".agents" / "harness.json"
        if manifest_path.is_file():
            repo_manifest = _load_json(manifest_path)
            manifest_source = str(manifest_path)
        else:
            override = _find_local_repo_override(repo_root, root)
            if override:
                repo_manifest = override
                manifest_source = str(root / "local_repos.json")

    raw_profiles = list(repo_manifest.get("profiles", []))
    profiles: list[str] = ["base"]
    for name in raw_profiles:
        if isinstance(name, str) and name not in profiles:
            profiles.append(name)

    merged: dict[str, Any] = {
        "harnesium_root": str(root),
        "repo_root": str(repo_root) if repo_root else "",
        "repo_name": repo_root.name if repo_root else "no-workspace",
        "repo_id": hashlib.sha1(str(repo_root or cwd or "none").encode()).hexdigest()[:12],
        "manifest_source": manifest_source,
        "profiles": profiles,
        "deny_shell": [],
        "force_ask_shell": [],
        "read_only": [],
        "builtin_checks": [],
        "gates": [],
        "state_files": [],
        "clean_room_enabled": False,
        "clean_room_deny_regex": [],
        "hpc_ssh_guard": False,
        "hpc_hosts": [],
        "stop_max_retries": int(repo_manifest.get("stop_max_retries", 2)),
        "stop_budget_seconds": int(repo_manifest.get("stop_budget_seconds", 60)),
        "require_acceptance": bool(repo_manifest.get("require_acceptance", False)),
    }

    list_keys = (
        "deny_shell",
        "force_ask_shell",
        "read_only",
        "builtin_checks",
        "gates",
        "state_files",
        "clean_room_deny_regex",
        "hpc_hosts",
    )

    def _merge_layer(layer: dict[str, Any]) -> None:
        for k in list_keys:
            items = layer.get(k)
            if isinstance(items, list):
                for item in items:
                    if item not in merged[k]:
                        merged[k].append(item)
        if layer.get("clean_room_enabled"):
            merged["clean_room_enabled"] = True
        if layer.get("hpc_ssh_guard"):
            merged["hpc_ssh_guard"] = True

    profiles_dir = root / "profiles"
    for prof_name in profiles:
        _merge_layer(_load_json(profiles_dir / f"{prof_name}.json"))

    _merge_layer(repo_manifest)
    return merged
