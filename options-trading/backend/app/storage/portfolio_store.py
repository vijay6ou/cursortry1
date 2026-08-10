"""Durable portfolio persistence (JSON on disk)."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_lock = threading.RLock()


def data_dir() -> Path:
    env = os.environ.get("APEX_DATA_DIR") or os.environ.get("OPTIONS_DATA_DIR")
    if env:
        p = Path(env)
    else:
        # options-trading/data (sibling of backend/) — excluded from deploy --delete
        # __file__ = .../backend/app/storage/portfolio_store.py → parents[3] = options-trading
        here = Path(__file__).resolve()
        root = here.parents[3]
        p = root / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def portfolios_path() -> Path:
    return data_dir() / "portfolios.json"


def tags_path() -> Path:
    return data_dir() / "strategy_tags.json"


def load_tags() -> list[dict[str, Any]]:
    path = tags_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return list(raw.get("tags") or [])
        if isinstance(raw, list):
            return raw
    except Exception as exc:
        logger.error("Failed to load strategy tags from %s: %s", path, exc)
    return []


def save_tags(tags: list[dict[str, Any]]) -> None:
    path = tags_path()
    tmp = path.with_suffix(".tmp")
    payload = {"version": 1, "tags": tags}
    with _lock:
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, default=str)
            tmp.replace(path)
        except Exception as exc:
            logger.error("Failed to persist strategy tags: %s", exc)
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass


def load_snapshots() -> list[dict[str, Any]]:
    path = portfolios_path()
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return list(raw.get("portfolios") or [])
        if isinstance(raw, list):
            return raw
    except Exception as exc:
        logger.error("Failed to load portfolios from %s: %s", path, exc)
    return []


def save_snapshots(snapshots: list[dict[str, Any]]) -> None:
    path = portfolios_path()
    tmp = path.with_suffix(".tmp")
    payload = {"version": 1, "portfolios": snapshots}
    with _lock:
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, default=str)
            tmp.replace(path)
            logger.info("Persisted %s portfolios → %s", len(snapshots), path)
        except Exception as exc:
            logger.error("Failed to persist portfolios: %s", exc)
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass


def runtime_to_snapshot(rt: Any) -> dict[str, Any]:
    cfg = rt.config.model_dump(mode="json")
    return {
        "config": cfg,
        "status": getattr(rt.status, "value", str(rt.status)),
        "messages": list(rt.messages or [])[-20:],
    }
