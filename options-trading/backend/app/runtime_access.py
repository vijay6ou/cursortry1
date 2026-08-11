"""Proxies that always point at the active SIM or LIVE broker / market feed."""

from __future__ import annotations

from app.brokers.runtime import active_broker, active_market


class _Proxy:
    def __init__(self, getter):
        object.__setattr__(self, "_getter", getter)

    def __getattr__(self, name):
        return getattr(self._getter(), name)

    def __setattr__(self, name, value):
        if name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._getter(), name, value)


broker = _Proxy(active_broker)
market_data = _Proxy(active_market)