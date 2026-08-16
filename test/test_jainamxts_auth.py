from broker.jainamxts.api.auth_api import authenticate_broker
from broker.jainamxts.baseurl import reset_runtime_state, set_unique_key
from broker.jainamxts.session_state import reset_session_state


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, session_payload, feed_payload=None):
        self.session_payload = session_payload
        self.feed_payload = feed_payload or {
            "type": "success",
            "result": {"token": "feed-token", "userID": "USER1"},
        }
        self.calls = []

    def post(self, url, json=None, headers=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        if url.endswith("/user/session"):
            return _FakeResponse(self.session_payload)
        if url.endswith("/auth/login"):
            return _FakeResponse(self.feed_payload)
        return _FakeResponse({"type": "error", "description": "unexpected url"}, 404)


def setup_function():
    reset_runtime_state()
    reset_session_state()


def teardown_function():
    reset_runtime_state()
    reset_session_state()


def test_session_login_uses_source_and_unique_key_not_dummy_access_token(monkeypatch, tmp_path):
    monkeypatch.setattr("broker.jainamxts.session_state._SESSION_PATH", tmp_path / "jainam.json")
    monkeypatch.setenv("BROKER_API_KEY", "interactive-app-key")
    monkeypatch.setenv("BROKER_API_SECRET", "interactive-secret")
    monkeypatch.setenv("BROKER_API_KEY_MARKET", "market-app-key")
    monkeypatch.setenv("BROKER_API_SECRET_MARKET", "market-secret")
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.jainam.in:6543")
    monkeypatch.setenv("JAINAM_SKIP_HOSTLOOKUP", "true")
    set_unique_key("unique-from-hostlookup")

    client = _FakeClient({"type": "success", "result": {"token": "interactive-token"}})
    monkeypatch.setattr("broker.jainamxts.api.auth_api.get_httpx_client", lambda: client)
    monkeypatch.setattr("broker.jainamxts.api.auth_api.maybe_hostlookup", lambda _client: "unique-from-hostlookup")

    token, feed, user_id, error = authenticate_broker("jainamxts")

    assert error is None
    assert token == "interactive-token"
    assert feed == "feed-token"
    assert user_id == "USER1"

    session_call = next(c for c in client.calls if c["url"].endswith("/user/session"))
    assert session_call["json"] == {
        "appKey": "interactive-app-key",
        "secretKey": "interactive-secret",
        "source": "WebAPI",
        "uniqueKey": "unique-from-hostlookup",
    }
    assert "accessToken" not in session_call["json"]


def test_session_login_surfaces_broker_description(monkeypatch, tmp_path):
    monkeypatch.setattr("broker.jainamxts.session_state._SESSION_PATH", tmp_path / "jainam.json")
    monkeypatch.setenv("BROKER_API_KEY", "interactive-app-key")
    monkeypatch.setenv("BROKER_API_SECRET", "interactive-secret")
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.jainam.in:6543")
    monkeypatch.setenv("JAINAM_SKIP_HOSTLOOKUP", "true")

    class ErrorClient(_FakeClient):
        def post(self, url, json=None, headers=None):
            self.calls.append({"url": url, "json": json, "headers": headers})
            return _FakeResponse(
                {"type": "error", "description": "Invalid AppKey or SecretKey"},
                status_code=400,
            )

    client = ErrorClient({"type": "error"})
    monkeypatch.setattr("broker.jainamxts.api.auth_api.get_httpx_client", lambda: client)
    monkeypatch.setattr("broker.jainamxts.api.auth_api.maybe_hostlookup", lambda _client: None)

    token, feed, user_id, error = authenticate_broker("jainamxts")
    assert token is None
    assert feed is None
    assert user_id is None
    assert error == "API error: Invalid AppKey or SecretKey"
