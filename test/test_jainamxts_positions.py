from broker.jainamxts.api.order_api import get_order_book, get_positions
from broker.jainamxts.mapping.order_data import map_position_data, transform_positions_data
from broker.jainamxts.session_state import (
    reset_session_state,
    set_from_login_result,
    set_session_state,
)


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, headers=None, params=None):
        self.calls.append({"url": url, "params": params})
        for suffix, payload in self.routes:
            if url.endswith(suffix):
                return _FakeResponse(payload)
        return _FakeResponse({"type": "error", "description": f"unexpected {url}"}, 404)


def test_dealer_positions_use_dealerpositions(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "broker.jainamxts.session_state._SESSION_PATH", tmp_path / "jainam.json"
    )
    reset_session_state()
    set_from_login_result(
        {
            "isInvestorClient": False,
            "userID": "DEALER01",
            "clientCodes": ["CLIENT1"],
            "token": "unused",
        }
    )
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.example.test")
    client = _FakeClient(
        [
            (
                "/portfolio/dealerpositions",
                {
                    "type": "success",
                    "result": {
                        "positionList": [
                            {
                                "ExchangeSegment": "NSEFO",
                                "TradingSymbol": "NIFTY 18AUG2026 CE 25000",
                                "Quantity": -50,
                                "ProductType": "NRML",
                                "ExchangeInstrumentId": "1",
                                "BuyAveragePrice": 0,
                                "SellAveragePrice": 10,
                            }
                        ]
                    },
                },
            )
        ]
    )
    monkeypatch.setattr("broker.jainamxts.api.order_api.get_httpx_client", lambda: client)

    data = get_positions("token")
    assert data["type"] == "success"
    assert client.calls[0]["url"].endswith("/portfolio/dealerpositions")
    assert client.calls[0]["params"]["dayOrNet"] == "NetWise"
    assert client.calls[0]["params"]["clientID"] == "CLIENT1"

    mapped = map_position_data(data)
    transformed = transform_positions_data(mapped)
    assert transformed[0]["exchange"] == "NFO"
    assert transformed[0]["quantity"] == -50
    assert "NIFTY" in transformed[0]["symbol"]


def test_investor_positions_fall_back_to_dealer(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "broker.jainamxts.session_state._SESSION_PATH", tmp_path / "jainam.json"
    )
    reset_session_state()
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.example.test")
    client = _FakeClient(
        [
            (
                "/portfolio/positions",
                {"type": "error", "description": "Data Not Available"},
            ),
            (
                "/portfolio/dealerpositions",
                {"type": "success", "result": {"positionList": [{"Quantity": 1}]}},
            ),
        ]
    )
    monkeypatch.setattr("broker.jainamxts.api.order_api.get_httpx_client", lambda: client)
    data = get_positions("token")
    assert data["type"] == "success"
    urls = [c["url"] for c in client.calls]
    assert any(u.endswith("/portfolio/positions") for u in urls)
    assert any(u.endswith("/portfolio/dealerpositions") for u in urls)


def test_dealer_order_book_uses_dealerorderbook(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "broker.jainamxts.session_state._SESSION_PATH", tmp_path / "jainam.json"
    )
    reset_session_state()
    set_session_state(is_investor_client=False, client_id="CLIENT1", persist=False)
    monkeypatch.setenv("JAINAM_BASE_URL", "https://smpa.example.test")
    client = _FakeClient(
        [("/orders/dealerorderbook", {"type": "success", "result": [{"AppOrderID": 1}]})]
    )
    monkeypatch.setattr("broker.jainamxts.api.order_api.get_httpx_client", lambda: client)
    data = get_order_book("token")
    assert data["type"] == "success"
    assert client.calls[0]["url"].endswith("/orders/dealerorderbook")


def test_transform_positions_handles_empty_list():
    assert transform_positions_data([]) == []
    assert transform_positions_data({"positionList": []}) == []
