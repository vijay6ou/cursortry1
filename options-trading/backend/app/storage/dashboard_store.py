"""Crash-safe dashboard memory backed by SQLite.

The JSON portfolio snapshot remains the engine's fast recovery checkpoint.  This
store complements it with durable UI workspace state, simulator books, users,
and one complete trading-book snapshot per IST minute.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.storage.portfolio_store import data_dir

logger = logging.getLogger(__name__)
_lock = threading.RLock()
_initialized: set[Path] = set()


def database_path() -> Path:
    return data_dir() / "dashboard_memory.sqlite3"


def _connect() -> sqlite3.Connection:
    path = database_path()
    conn = sqlite3.connect(path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA busy_timeout=15000")
    if path not in _initialized:
        with _lock:
            if path not in _initialized:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS app_state (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS minute_snapshots (
                        day TEXT NOT NULL,
                        minute TEXT NOT NULL,
                        captured_at TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        net_pnl REAL NOT NULL DEFAULT 0,
                        portfolio_count INTEGER NOT NULL DEFAULT 0,
                        order_count INTEGER NOT NULL DEFAULT 0,
                        position_count INTEGER NOT NULL DEFAULT 0,
                        payload_json TEXT NOT NULL,
                        PRIMARY KEY (day, minute)
                    );
                    CREATE INDEX IF NOT EXISTS idx_minute_snapshots_captured
                    ON minute_snapshots(captured_at);
                    """
                )
                conn.commit()
                _initialized.add(path)
    return conn


def save_state(key: str, value: Any) -> None:
    payload = json.dumps(value, separators=(",", ":"), default=str)
    now = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with _lock, _connect() as conn:
        conn.execute(
            """
            INSERT INTO app_state(key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json=excluded.value_json,
                updated_at=excluded.updated_at
            """,
            (key, payload, now),
        )


def load_state(key: str, default: Any = None) -> Any:
    try:
        with _lock, _connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_state WHERE key = ?", (key,)
            ).fetchone()
        return json.loads(row["value_json"]) if row else default
    except Exception as exc:
        logger.error("Failed to load dashboard state %s: %s", key, exc)
        return default


def save_minute_snapshot(captured_at: datetime, payload: dict[str, Any]) -> None:
    """Upsert the latest complete book for an IST minute."""
    day = captured_at.strftime("%Y-%m-%d")
    minute = captured_at.strftime("%H:%M")
    orders = payload.get("orders") or []
    positions = payload.get("positions") or []
    portfolios = payload.get("portfolios") or []
    net_pnl = sum(float(p.get("pnl") or 0) for p in positions)
    raw = json.dumps(payload, separators=(",", ":"), default=str)
    with _lock, _connect() as conn:
        conn.execute(
            """
            INSERT INTO minute_snapshots(
                day, minute, captured_at, mode, net_pnl,
                portfolio_count, order_count, position_count, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(day, minute) DO UPDATE SET
                captured_at=excluded.captured_at,
                mode=excluded.mode,
                net_pnl=excluded.net_pnl,
                portfolio_count=excluded.portfolio_count,
                order_count=excluded.order_count,
                position_count=excluded.position_count,
                payload_json=excluded.payload_json
            """,
            (
                day,
                minute,
                captured_at.isoformat(timespec="seconds"),
                str(payload.get("trading_mode") or "SIM"),
                round(net_pnl, 2),
                len(portfolios),
                len(orders),
                len(positions),
                raw,
            ),
        )
        retention_days = max(1, int(os.environ.get("APEX_HISTORY_RETENTION_DAYS", "180")))
        cutoff = (captured_at.date() - timedelta(days=retention_days)).isoformat()
        conn.execute("DELETE FROM minute_snapshots WHERE day < ?", (cutoff,))


def load_minute_snapshots(
    day: str,
    *,
    limit: int = 1440,
    include_payload: bool = True,
    minute: str | None = None,
) -> list[dict[str, Any]]:
    columns = (
        "day, minute, captured_at, mode, net_pnl, portfolio_count, "
        "order_count, position_count"
    )
    if include_payload:
        columns += ", payload_json"
    lim = max(1, min(int(limit), 10080))
    with _lock, _connect() as conn:
        if minute:
            rows = conn.execute(
                f"SELECT {columns} FROM minute_snapshots "
                "WHERE day = ? AND minute = ? LIMIT 1",
                (day, minute),
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {columns} FROM minute_snapshots WHERE day = ? "
                "ORDER BY minute ASC LIMIT ?",
                (day, lim),
            ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if include_payload:
            try:
                item["payload"] = json.loads(item.pop("payload_json"))
            except Exception:
                item["payload"] = {}
        out.append(item)
    return out


def storage_status() -> dict[str, Any]:
    path = database_path()
    with _lock, _connect() as conn:
        integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
        states = conn.execute("SELECT COUNT(*) FROM app_state").fetchone()[0]
        snapshots = conn.execute("SELECT COUNT(*) FROM minute_snapshots").fetchone()[0]
        latest = conn.execute(
            "SELECT captured_at FROM minute_snapshots ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
    configured_dir = os.environ.get("APEX_DATA_DIR") or os.environ.get("OPTIONS_DATA_DIR")
    return {
        "database": str(path),
        "data_dir": str(path.parent),
        "external_data_dir_configured": bool(configured_dir),
        "integrity": integrity,
        "state_records": states,
        "minute_snapshots": snapshots,
        "latest_snapshot_at": latest[0] if latest else None,
        "retention_days": max(
            1, int(os.environ.get("APEX_HISTORY_RETENTION_DAYS", "180"))
        ),
        "deployment_note": (
            "Backed by configured data directory; ensure the path is a persistent volume."
            if configured_dir
            else "Local data directory only; mount APEX_DATA_DIR for redeployment durability."
        ),
    }
