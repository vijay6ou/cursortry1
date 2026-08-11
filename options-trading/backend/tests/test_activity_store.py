"""Activity store — every event kept with complete details."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture()
def activity_tmpdir(tmp_path, monkeypatch):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    return tmp_path


def test_append_and_load_newest_first(activity_tmpdir):
    from app.storage.activity_store import append_activity, load_activity

    day = "2026-08-10"
    a = append_activity(
        day,
        {
            "id": "a1",
            "ts_ms": 1000,
            "level": "info",
            "kind": "event",
            "text": "first",
            "details": {"qty": 50},
        },
    )
    b = append_activity(
        day,
        {
            "id": "a2",
            "ts_ms": 2000,
            "level": "ok",
            "kind": "chain",
            "text": "second",
            "details": {
                "legs": [{"transaction": "SELL", "qty": 75, "strike": 24500}],
            },
        },
    )
    assert a["details"]["qty"] == 50
    assert b["details"]["legs"][0]["qty"] == 75

    rows = load_activity(day)
    assert [r["id"] for r in rows] == ["a2", "a1"]
    assert rows[0]["details"]["legs"][0]["strike"] == 24500
    assert (activity_tmpdir / f"activity_{day}.jsonl").exists()


def test_clear_activity(activity_tmpdir):
    from app.storage.activity_store import append_activity, clear_activity, load_activity

    day = "2026-08-10"
    append_activity(day, {"id": "x", "text": "bye", "ts_ms": 1})
    n = clear_activity(day)
    assert n == 1
    assert load_activity(day) == []


def test_merge_dedupes(activity_tmpdir):
    from app.storage.activity_store import merge_activity

    local = [{"id": "1", "ts_ms": 10, "text": "a"}, {"id": "2", "ts_ms": 20, "text": "b"}]
    server = [{"id": "2", "ts_ms": 20, "text": "b"}, {"id": "3", "ts_ms": 30, "text": "c"}]
    merged = merge_activity(local, server)
    assert [m["id"] for m in merged] == ["3", "2", "1"]


def test_record_event_writes_disk(activity_tmpdir, monkeypatch):
    from app.engine import activity as act
    from app.storage.activity_store import load_activity

    class FakeIst:
        def strftime(self, fmt):
            return "2026-08-10" if fmt == "%Y-%m-%d" else "10/08/2026, 12:00:00"

    monkeypatch.setattr(act, "now_ist", lambda: FakeIst())
    monkeypatch.setattr(act, "ist_ts_str", lambda dt=None: "10/08/2026, 12:00:00")

    saved = act.record_event(
        level="ok",
        kind="adjust",
        text="Add qty 50%",
        details={
            "portfolio_id": "p1",
            "legs": [{"leg_id": 1, "filled_qty": 75, "status": "Open"}],
        },
    )
    assert saved["kind"] == "adjust"
    rows = load_activity("2026-08-10")
    assert rows[0]["details"]["legs"][0]["filled_qty"] == 75
