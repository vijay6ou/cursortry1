"""Durable activity / audit log (JSONL on disk) — survives refresh & deploys."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.storage.portfolio_store import data_dir

logger = logging.getLogger(__name__)

_lock = threading.RLock()


def activity_path(day: str) -> Path:
    """day = IST date 'YYYY-MM-DD'."""
    return data_dir() / f"activity_{day}.jsonl"


def _normalize_entry(entry: dict[str, Any], day: str) -> dict[str, Any]:
    out = dict(entry or {})
    out.setdefault("id", f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}")
    out.setdefault("day", day)
    out.setdefault("level", "info")
    out.setdefault("kind", "event")
    out.setdefault("text", "")
    out.setdefault("details", {})
    if not isinstance(out.get("details"), dict):
        out["details"] = {"raw": out.get("details")}
    if "ts_ms" not in out or not isinstance(out.get("ts_ms"), (int, float)):
        out["ts_ms"] = int(time.time() * 1000)
    return out


def append_activity(day: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Append one activity event. Returns the normalized entry."""
    norm = _normalize_entry(entry, day)
    try:
        with _lock:
            with activity_path(day).open("a", encoding="utf-8") as f:
                f.write(json.dumps(norm, default=str) + "\n")
                f.flush()
                os.fsync(f.fileno())
    except Exception as exc:
        logger.error("Failed to append activity: %s", exc)
    return norm


def append_activity_many(day: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not entries:
        return []
    out: list[dict[str, Any]] = []
    try:
        with _lock:
            with activity_path(day).open("a", encoding="utf-8") as f:
                for entry in entries:
                    norm = _normalize_entry(entry, day)
                    f.write(json.dumps(norm, default=str) + "\n")
                    out.append(norm)
                f.flush()
                os.fsync(f.fileno())
    except Exception as exc:
        logger.error("Failed to append activity batch: %s", exc)
    return out


def load_activity(day: str, *, limit: int = 5000) -> list[dict[str, Any]]:
    """Load today's activity newest-first (UI order)."""
    path = activity_path(day)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    continue
    except Exception as exc:
        logger.error("Failed to load activity: %s", exc)
        return []
    # File is chronological append; UI wants newest first
    rows.reverse()
    if limit and len(rows) > limit:
        rows = rows[:limit]
    return rows


def clear_activity(day: str) -> int:
    """Clear today's activity file. Returns prior approximate count."""
    path = activity_path(day)
    count = 0
    with _lock:
        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as f:
                    count = sum(1 for line in f if line.strip())
            except Exception:
                count = 0
            try:
                path.unlink()
            except Exception as exc:
                logger.error("Failed to clear activity: %s", exc)
    return count


def merge_activity(
    local: list[dict[str, Any]], server: list[dict[str, Any]], *, limit: int = 5000
) -> list[dict[str, Any]]:
    """Merge by id, newest first."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for e in list(local or []) + list(server or []):
        eid = str(e.get("id") or "")
        if not eid or eid in seen:
            continue
        seen.add(eid)
        out.append(e)
    out.sort(key=lambda x: int(x.get("ts_ms") or 0), reverse=True)
    return out[:limit]
