"""Dashboard PIN auth tests."""

import os

from fastapi.testclient import TestClient


def test_pin_gate_blocks_and_unlocks(monkeypatch):
    monkeypatch.setenv("DASHBOARD_PIN", "482913")
    monkeypatch.setenv("DASHBOARD_SESSION_SECRET", "test-secret-key")
    monkeypatch.setenv("TRADING_MODE", "SIM")

    from app.core.settings import reload_settings
    from app.main import app
    from app.api import auth as auth_api

    reload_settings()
    assert auth_api.auth_required() is True

    c = TestClient(app)
    assert c.get("/health").status_code == 200
    blocked = c.get("/api/portfolios")
    assert blocked.status_code == 401

    bad = c.post("/api/auth/login", json={"pin": "000000"})
    assert bad.status_code == 401

    ok = c.post("/api/auth/login", json={"pin": "482913"})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert token

    st = c.get("/api/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert st.json()["authenticated"] is True

    allowed = c.get("/api/portfolios", headers={"Authorization": f"Bearer {token}"})
    assert allowed.status_code == 200


def test_auth_disabled_without_pin(monkeypatch):
    monkeypatch.delenv("DASHBOARD_PIN", raising=False)
    monkeypatch.setenv("DASHBOARD_PIN", "")
    monkeypatch.setenv("TRADING_MODE", "SIM")
    from app.core.settings import reload_settings
    from app.api import auth as auth_api

    reload_settings()
    # empty pin disables gate
    assert auth_api.auth_required() is False
