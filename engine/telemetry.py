"""Append-only RRSI telemetry writer for Harnesium events.jsonl."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from .config import get_root


def record_event(
    *,
    runtime: str,
    event: str,
    repo: str,
    outcome: str,
    rule_id: str = "",
    detail: str = "",
    extra: dict[str, Any] | None = None,
    detail_limit: int | None = 240,
) -> None:
    """Append one JSONL line to HARNESIUM_ROOT/events.jsonl.

    ``detail`` is cut to ``detail_limit`` characters to keep routine rows compact;
    pass ``detail_limit=None`` for events (such as Stop escalations) that must be kept whole.
    """
    path = get_root() / "events.jsonl"
    row: dict[str, Any] = {
        "ts": dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
        "runtime": runtime,
        "event": event,
        "repo": repo,
        "outcome": outcome,
    }
    if rule_id:
        row["rule_id"] = rule_id
    if detail:
        row["detail"] = detail if detail_limit is None else detail[:detail_limit]
    if extra:
        row.update(extra)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        # Telemetry must never break hook execution
        pass
