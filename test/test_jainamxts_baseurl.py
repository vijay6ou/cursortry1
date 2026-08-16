from broker.jainamxts.baseurl import (
    DEFAULT_BASE_URL,
    get_base_url,
    get_interactive_url,
    get_market_data_url,
    get_unique_key,
    maybe_hostlookup,
    reset_runtime_state,
)


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def post(self, url, json=None, headers=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return _FakeResponse(self.payload)


def setup_function():
    reset_runtime_state()


def teardown_function():
    reset_runtime_state()


def test_default_jainam_urls(monkeypatch):
    monkeypatch.delenv("JAINAM_BASE_URL", raising=False)
    monkeypatch.delenv("JAINAM_MARKET_PREFIX", raising=False)
    assert get_base_url() == DEFAULT_BASE_URL
    assert get_interactive_url() == f"{DEFAULT_BASE_URL}/interactive"
    assert get_market_data_url() == f"{DEFAULT_BASE_URL}/apibinarymarketdata"


def test_smpa_env_override(monkeypatch):
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.jainam.in:6543")
    monkeypatch.setenv("JAINAM_MARKET_PREFIX", "apibinarymarketdata")
    assert get_base_url() == "https://smpa.jainam.in:6543"
    assert get_interactive_url() == "https://smpa.jainam.in:6543/interactive"
    assert get_market_data_url() == "https://smpa.jainam.in:6543/apibinarymarketdata"


def test_hostlookup_sets_unique_key_and_strips_path(monkeypatch):
    monkeypatch.setenv("JAINAM_HOSTLOOKUP_URL", "https://smpa.jainam.in:6543/hostlookup")
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.jainam.in:6543")
    client = _FakeClient(
        {
            "type": "success",
            "result": {
                "uniqueKey": "abc123unique",
                "connectionString": "https://smpa.jainam.in:6543/11hostlookup",
            },
        }
    )
    key = maybe_hostlookup(client)
    assert key == "abc123unique"
    assert get_unique_key() == "abc123unique"
    assert get_base_url() == "https://smpa.jainam.in:6543"
    assert client.calls[0]["url"] == "https://smpa.jainam.in:6543/hostlookup"
    assert client.calls[0]["json"]["accessPassword"]


def test_hostlookup_skipped_when_disabled(monkeypatch):
    monkeypatch.setenv("JAINAM_SKIP_HOSTLOOKUP", "true")
    monkeypatch.setenv("JAINAM_HOSTLOOKUP_URL", "https://smpa.jainam.in:6543/hostlookup")
    client = _FakeClient({"type": "success", "result": {}})
    assert maybe_hostlookup(client) is None
    assert client.calls == []
