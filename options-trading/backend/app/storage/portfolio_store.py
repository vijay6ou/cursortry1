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


def pnl_ticks_path(day: str) -> Path:
    """day = IST date 'YYYY-MM-DD' — JSONL file of {t, minute, pnl} ticks."""
    return data_dir() / f"pnl_ticks_{day}.jsonl"


def append_pnl_tick(day: str, tick: dict[str, Any]) -> None:
    try:
        with _lock:
            with pnl_ticks_path(day).open("a", encoding="utf-8") as f:
                f.write(json.dumps(tick, default=str) + "\n")
    except Exception as exc:
        logger.error("Failed to append pnl tick: %s", exc)


def load_pnl_ticks(day: str) -> list[dict[str, Any]]:
    path = pnl_ticks_path(day)
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    except Exception as exc:
        logger.error("Failed to load pnl ticks: %s", exc)
    return out


def runtime_to_snapshot(rt: Any) -> dict[str, Any]:
    """Full runtime snapshot — legs, fills, avg entries, PnL, Tgt/SL baselines.

    Restart must not lose the live book: exit criteria only work if the
    entry premiums / filled qty / SL prices survive.
    """
    return {"version": 2, "runtime": rt.model_dump(mode="json")}
