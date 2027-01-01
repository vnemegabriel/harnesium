"""Hand-off of Stop escalations to the human on runtimes whose Stop hook cannot display text.

Antigravity's Stop contract only reads ``decision`` and uses ``reason`` when the decision is
"continue", so an escalation that allows the stop has no channel to the human. The report is
queued per conversation and delivered by the next ``PreInvocation`` hook as an ``errorMessage``
step, which Antigravity displays without sending to the model. The lookup is a single file stat,
so it stays cheap on every model call.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from .config import get_root


def _pending_path(session_id: str) -> Path:
    key = hashlib.sha1((session_id or "default").encode("utf-8")).hexdigest()[:16]
    return get_root() / "state" / "escalations" / "pending" / f"{key}.txt"


def queue_pending(session_id: str, message: str) -> None:
    path = _pending_path(session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(message, encoding="utf-8")
    except OSError:
        pass


def pop_pending(session_id: str) -> str | None:
    path = _pending_path(session_id)
    if not path.is_file():
        return None
    try:
        message = path.read_text(encoding="utf-8")
        path.unlink()
    except OSError:
        return None
    return message or None
