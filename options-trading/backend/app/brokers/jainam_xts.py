"""Jainam Symphony XTS Interactive + Binary Market Data client (live trading)."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from typing import Any, Optional
from uuid import uuid4

import httpx

from app.core.enums import (
    Exchange,
    OptionType,
    OrderStatus,
    OrderType,
    Product,
    TransactionType,
)
from app.core.settings import Settings, get_settings
from app.models.schemas import Order, Position

logger = logging.getLogger("options.jainam")

_TRANSIENT_NETWORK = (
    "handshake",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "connection reset",
    "connecterror",
    "network is unreachable",
    "name or service not known",
    "ssl",
)

_AUTH_DEAD = (
    "Invalid Token",
    "Token/Authorization",
    "Unauthorized",
    "e-session-",
)


def is_transient_network_error(err: Any) -> bool:
    s = str(err or "").lower()
    return any(t in s for t in _TRANSIENT_NETWORK)


def is_auth_session_error(err: Any) -> bool:
    s = str(err or "")
    return any(t in s for t in _AUTH_DEAD)

EXCHANGE_SEGMENT = {
    Exchange.NSEFO: "NSEFO",
    Exchange.BSEFO: "BSEFO",
}

# SMPD expects title-case order types (Broker API Reference)
ORDER_TYPE_MAP = {
    OrderType.MARKET: "Market",
    OrderType.LIMIT: "Limit",
    OrderType.SL_LIMIT: "StopLimit",
}

# Numeric exchangeSegment for market-data instrument APIs
SEGMENT_CODE = {
    "NSECM": 1,
    "NSEFO": 2,
    "NSECD": 3,
    "BSECM": 11,
    "BSEFO": 12,
    Exchange.NSEFO: 2,
    Exchange.BSEFO: 12,
}


class JainamAPIError(RuntimeError):
    def __init__(self, message: str, payload: Any = None):
        super().__init__(message)
        self.payload = payload


class JainamXTSClient:
    """REST client for Jainam SMPC Interactive + Binary Market Data APIs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._lock = threading.RLock()
        self.unique_key: Optional[str] = None
        self.connection_string: Optional[str] = None
        self._base_url_override: Optional[str] = None
        self.interactive_token: Optional[str] = None
        self.market_token: Optional[str] = None
        self.user_id: Optional[str] = None
        self.dealer_pro_id: Optional[str] = None
        self.is_investor_client: bool = True
        self.client_codes: list[str] = []
        self.interactive_logged_in: bool = False
        self.market_logged_in: bool = False
        self.last_error: Optional[str] = None
        self._verify = not self.settings.jainam_disable_ssl_verify
        self._http: Optional[httpx.Client] = None
        self._last_login_at: float = 0.0
        self._login_generation: int = 0

    @property
    def root(self) -> str:
        return (self._base_url_override or self.settings.jainam_base_url).rstrip("/")

    @property
    def market_root_prefix(self) -> str:
        return f"/{self.settings.jainam_market_prefix.strip('/')}"

    def _timeout(self) -> httpx.Timeout:
        # Split timeouts: SSL handshake to Jainam can be slow from cloud VPS.
        total = float(self.settings.jainam_timeout_seconds or 30.0)
        connect = max(20.0, min(total, 45.0))
        read = max(total, 45.0)
        return httpx.Timeout(connect=connect, read=read, write=read, pool=connect)

    def _client(self) -> httpx.Client:
        """Reuse one HTTP client — fresh clients force a new TLS handshake each call."""
        if self._http is None or self._http.is_closed:
            self._http = httpx.Client(
                timeout=self._timeout(),
                verify=self._verify,
                limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
                http2=False,
            )
        return self._http

    def _reset_http(self) -> None:
        if self._http is not None:
            try:
                self._http.close()
            except Exception:
                pass
            self._http = None

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: Optional[str] = None,
        json_body: Any = None,
        params: Optional[dict] = None,
        data: Any = None,
        retries: int = 3,
    ) -> dict:
        url = path if path.startswith("http") else f"{self.root}{path}"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = token

        last_exc: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                client = self._client()
                resp = client.request(
                    method,
                    url,
                    headers=headers,
                    json=json_body if data is None else None,
                    content=data,
                    params=params,
                )
                break
            except (
                httpx.ConnectTimeout,
                httpx.ReadTimeout,
                httpx.WriteTimeout,
                httpx.PoolTimeout,
                httpx.ConnectError,
                httpx.RemoteProtocolError,
            ) as exc:
                last_exc = exc
                logger.warning(
                    "Jainam %s %s network attempt %s/%s: %s",
                    method,
                    path,
                    attempt,
                    retries,
                    exc,
                )
                self._reset_http()
                if attempt >= retries:
                    self.last_error = str(exc)
                    raise JainamAPIError(
                        f"Broker network timeout/unreachable: {exc}",
                        {"transient": True},
                    ) from exc
                time.sleep(min(1.5 * attempt, 4.0))
            except httpx.HTTPError as exc:
                self.last_error = str(exc)
                raise JainamAPIError(f"Broker HTTP error: {exc}") from exc
        else:
            raise JainamAPIError(f"Broker network timeout/unreachable: {last_exc}")

        try:
            payload = resp.json()
        except Exception:
            raise JainamAPIError(
                f"Non-JSON response {method} {url} ({resp.status_code}): {resp.text[:300]}"
            )
        # XTS uses type true/false or success/error
        typ = payload.get("type")
        if typ in (False, "error") or (
            isinstance(typ, str) and typ.lower() == "error"
        ):
            desc = payload.get("description") or payload.get("message") or "API error"
            code = payload.get("code") or ""
            self.last_error = str(desc)
            raise JainamAPIError(
                f"{desc}" + (f" [{code}]" if code else "") + f" ({method} {url})",
                payload,
            )
        return payload

    # ------------------------------------------------------------------ auth
    def hostlookup(self) -> dict:
        body = {
            "accessPassword": self.settings.jainam_hostlookup_password,
            "version": self.settings.jainam_hostlookup_version,
        }
        # Some gateways expect lowercase keys
        try:
            payload = self._request(
                "POST", self.settings.jainam_hostlookup_url, json_body=body
            )
        except JainamAPIError:
            payload = self._request(
                "POST",
                self.settings.jainam_hostlookup_url,
                json_body={
                    "accesspassword": self.settings.jainam_hostlookup_password,
                    "version": self.settings.jainam_hostlookup_version,
                },
            )
        result = payload.get("result") or {}
        self.unique_key = result.get("uniqueKey") or result.get("UniqueKey")
        self.connection_string = result.get("connectionString") or result.get(
            "ConnectionString"
        )
        # Apply connectionString as API root only when it is a clean host root.
        # Some SMPA responses append "/11hostlookup" etc. — strip those paths.
        if self.connection_string:
            from urllib.parse import urlparse

            cs = str(self.connection_string).strip().rstrip("/")
            if not cs.startswith("http"):
                cs = f"https://{cs}"
            parsed = urlparse(cs)
            path = (parsed.path or "").lower()
            if "hostlookup" in path or path not in ("", "/"):
                cs = f"{parsed.scheme}://{parsed.netloc}"
            if parsed.netloc:
                self._base_url_override = cs.rstrip("/")
        logger.info(
            "Hostlookup OK uniqueKey=%s conn=%s root=%s",
            (self.unique_key or "")[:8] + "...",
            self.connection_string,
            self.root,
        )
        return result

    def interactive_login(self) -> dict:
        if not self.settings.interactive_ready():
            raise JainamAPIError(
                "Missing JAINAM_INTERACTIVE_APP_KEY / JAINAM_INTERACTIVE_SECRET_KEY"
            )
        # SMPA / most XTS gateways: HostLookup first for uniqueKey (+ connectionString)
        if (
            not self.settings.jainam_skip_hostlookup
            and self.settings.jainam_hostlookup_url
            and not self.unique_key
        ):
            try:
                self.hostlookup()
            except Exception as exc:
                logger.warning("Hostlookup skipped/failed: %s", exc)

        body: dict[str, Any] = {
            "appKey": self.settings.jainam_interactive_app_key,
            "secretKey": self.settings.jainam_interactive_secret_key,
            "source": self.settings.jainam_source,
        }
        if self.unique_key:
            body["uniqueKey"] = self.unique_key

        payload = self._request("POST", "/interactive/user/session", json_body=body)
        result = payload.get("result") or {}
        self.interactive_token = result.get("token")
        self.user_id = result.get("userID")
        self.dealer_pro_id = result.get("dealerProId") or None
        self.is_investor_client = bool(result.get("isInvestorClient", True))
        codes = result.get("clientCodes") or []
        if isinstance(codes, list):
            self.client_codes = [str(c) for c in codes]
        self.interactive_logged_in = bool(self.interactive_token)
        self.last_error = None
        logger.info(
            "Interactive login OK user=%s investor=%s client=%s",
            self.user_id,
            self.is_investor_client,
            self._client_id_for_orders(),
        )
        return result

    def market_login(self) -> dict:
        if not self.settings.market_ready():
            raise JainamAPIError(
                "Missing JAINAM_MARKET_APP_KEY / JAINAM_MARKET_SECRET_KEY"
            )
        body = {
            "appKey": self.settings.jainam_market_app_key,
            "secretKey": self.settings.jainam_market_secret_key,
            "source": self.settings.jainam_source,
        }
        payload = self._request(
            "POST", f"{self.market_root_prefix}/auth/login", json_body=body
        )
        result = payload.get("result") or {}
        self.market_token = result.get("token")
        self.market_logged_in = bool(self.market_token)
        self.last_error = None
        logger.info("Market data login OK")
        return result

    def login_all(self, *, force: bool = False) -> dict:
        with self._lock:
            # Pick up latest .env / mode after reload_settings()
            self.settings = get_settings()
            self._verify = not self.settings.jainam_disable_ssl_verify
            now = time.time()
            # Avoid stacked logins from ping-repair + UI — each login kills prior tokens.
            if (
                not force
                and self.interactive_logged_in
                and self.market_logged_in
                and self.interactive_token
                and self.market_token
                and (now - self._last_login_at) < 60
            ):
                logger.info("Reuse fresh Jainam session (%.0fs old)", now - self._last_login_at)
                return {
                    "interactive": {
                        "userID": self.user_id,
                        "isInvestorClient": self.is_investor_client,
                        "clientCodes": self.client_codes,
                    },
                    "market": {"loggedIn": self.market_logged_in},
                    "uniqueKeySet": bool(self.unique_key),
                    "connectionString": self.connection_string,
                    "reused": True,
                }

            self._login_generation += 1
            gen = self._login_generation
            interactive = self.interactive_login()
            market = self.market_login()
            # Another login started while we held the lock? (shouldn't with RLock same thread)
            if gen != self._login_generation:
                logger.warning("Login generation superseded — keeping newest tokens")
            self._last_login_at = time.time()
            self.last_error = None
            return {
                "interactive": {
                    "userID": self.user_id,
                    "isInvestorClient": self.is_investor_client,
                    "clientCodes": self.client_codes,
                },
                "market": {"loggedIn": self.market_logged_in},
                "uniqueKeySet": bool(self.unique_key),
                "connectionString": self.connection_string,
                "reused": False,
            }

    def logout(self) -> None:
        with self._lock:
            try:
                if self.interactive_token:
                    self._request(
                        "DELETE",
                        "/interactive/user/session",
                        token=self.interactive_token,
                        params=self._client_params(),
                    )
            except Exception as exc:
                logger.warning("Interactive logout: %s", exc)
            try:
                if self.market_token:
                    self._request(
                        "DELETE",
                        f"{self.market_root_prefix}/auth/logout",
                        token=self.market_token,
                    )
            except Exception as exc:
                logger.warning("Market logout: %s", exc)
            self.interactive_token = None
            self.market_token = None
            self.interactive_logged_in = False
            self.market_logged_in = False
            self.unique_key = None
            self.connection_string = None
            self._base_url_override = None
            self.last_error = None

    def _client_id_for_orders(self) -> Optional[str]:
        """Trading client code: env override → clientCodes[0] → dealerProId → userID."""
        if self.settings.jainam_client_id:
            return self.settings.jainam_client_id
        if self.is_investor_client:
            return None
        if self.client_codes:
            return self.client_codes[0]
        if self.dealer_pro_id:
            return str(self.dealer_pro_id)
        return self.user_id

    def _client_params(self) -> dict:
        """Params for dealer order/position books."""
        params: dict[str, str] = {}
        if not self.is_investor_client:
            cid = self._client_id_for_orders()
            if cid:
                params["clientID"] = cid
        return params

    def _balance_params(self) -> dict:
        """Balance must use login userID (not trading client code) for dealers."""
        params: dict[str, str] = {}
        if self.user_id:
            params["clientID"] = self.user_id
        return params

    def status(self) -> dict:
        return {
            "broker": "JAINAM_XTS",
            "base_url": self.root,
            "market_prefix": self.settings.jainam_market_prefix,
            "trading_mode": self.settings.trading_mode,
            "interactive_logged_in": self.interactive_logged_in,
            "market_logged_in": self.market_logged_in,
            "user_id": self.user_id,
            "is_investor_client": self.is_investor_client,
            "client_id": self._client_id_for_orders(),
            "interactive_keys_configured": self.settings.interactive_ready(),
            "market_keys_configured": self.settings.market_ready(),
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------------ market
    def get_master(self, segments: list[str] | None = None) -> str:
        """Returns instrument master as text (pipe-delimited)."""
        if not self.market_token:
            self.market_login()
        segments = segments or ["NSEFO", "BSEFO"]
        payload = self._request(
            "POST",
            f"{self.market_root_prefix}/instruments/master",
            token=self.market_token,
            json_body={"exchangeSegmentList": segments},
        )
        result = payload.get("result")
        if isinstance(result, str):
            return result
        if isinstance(result, dict) and "instrumentMaster" in result:
            return str(result["instrumentMaster"])
        return json.dumps(result)

    def get_quotes(
        self,
        instruments: list[dict],
        xts_message_code: int = 1512,
        publish_format: str = "JSON",
    ) -> dict:
        """Snapshot quotes. Hard cap 50 instruments — caller should chunk."""
        if not self.market_token:
            self.market_login()
        # Normalize segment to int codes expected by binary market data
        norm: list[dict] = []
        for inst in instruments:
            seg = inst.get("exchangeSegment")
            if isinstance(seg, str) and not seg.isdigit():
                seg = SEGMENT_CODE.get(seg, seg)
            elif isinstance(seg, str) and seg.isdigit():
                seg = int(seg)
            norm.append(
                {
                    "exchangeSegment": seg,
                    "exchangeInstrumentID": int(inst["exchangeInstrumentID"]),
                }
            )
        out: dict = {"listQuotes": [], "quotesList": []}
        for i in range(0, max(len(norm), 1), 50):
            chunk = norm[i : i + 50]
            if not chunk:
                break
            payload = self._request(
                "POST",
                f"{self.market_root_prefix}/instruments/quotes",
                token=self.market_token,
                data=json.dumps(
                    {
                        "instruments": chunk,
                        "xtsMessageCode": xts_message_code,
                        "publishFormat": publish_format,
                    }
                ),
            )
            result = payload.get("result") or {}
            if isinstance(result, dict):
                out["listQuotes"].extend(result.get("listQuotes") or [])
                out["quotesList"].extend(result.get("quotesList") or [])
                out.setdefault("mdp", result.get("mdp"))
            else:
                return result
        return out

    def get_expiries(
        self, symbol: str, exchange_segment: str | int = "NSEFO", series: str = "OPTIDX"
    ) -> list:
        if not self.market_token:
            self.market_login()
        seg = SEGMENT_CODE.get(exchange_segment, exchange_segment)
        payload = self._request(
            "GET",
            f"{self.market_root_prefix}/instruments/instrument/expiryDate",
            token=self.market_token,
            params={
                "exchangeSegment": str(seg),
                "series": series,
                "symbol": symbol,
            },
        )
        result = payload.get("result") or []
        return result if isinstance(result, list) else []

    def resolve_option(
        self,
        *,
        symbol: str,
        expiry_date: str,
        option_type: str,
        strike_price: float | int,
        exchange_segment: str | int = "NSEFO",
        series: str = "OPTIDX",
    ) -> list[dict]:
        """Resolve CE/PE contract → exchangeInstrumentID + lot. expiryDate e.g. 11Aug2026."""
        if not self.market_token:
            self.market_login()
        seg = SEGMENT_CODE.get(exchange_segment, exchange_segment)
        payload = self._request(
            "GET",
            f"{self.market_root_prefix}/instruments/instrument/optionSymbol",
            token=self.market_token,
            params={
                "exchangeSegment": str(seg),
                "series": series,
                "symbol": symbol,
                "expiryDate": expiry_date,
                "optionType": option_type,
                "strikePrice": int(strike_price),
            },
        )
        result = payload.get("result") or []
        return result if isinstance(result, list) else [result]

    def search_instruments(self, search_string: str) -> list:
        if not self.market_token:
            self.market_login()
        payload = self._request(
            "GET",
            f"{self.market_root_prefix}/search/instruments",
            token=self.market_token,
            params={"searchString": search_string, "source": self.settings.jainam_source},
        )
        result = payload.get("result") or []
        return result if isinstance(result, list) else []

    # ------------------------------------------------------------------ orders
    def place_order(
        self,
        *,
        exchange_segment: str,
        exchange_instrument_id: int,
        product_type: str,
        order_type: str,
        order_side: str,
        quantity: int,
        limit_price: float = 0,
        stop_price: float = 0,
        disclosed_quantity: int = 0,
        time_in_force: str = "DAY",
        order_unique_identifier: Optional[str] = None,
    ) -> dict:
        if not self.interactive_token:
            self.interactive_login()
        body: dict[str, Any] = {
            "exchangeSegment": exchange_segment,
            "exchangeInstrumentID": int(exchange_instrument_id),
            "productType": product_type,
            "orderType": order_type,
            "orderSide": order_side,
            "timeInForce": time_in_force,
            "disclosedQuantity": disclosed_quantity,
            "orderQuantity": int(quantity),
            "limitPrice": float(limit_price or 0),
            "stopPrice": float(stop_price or 0),
            "orderUniqueIdentifier": order_unique_identifier or uuid4().hex[:12],
            "apiOrderSource": self.settings.jainam_api_order_source,
        }
        cid = self._client_id_for_orders()
        if cid:
            body["clientID"] = cid
        payload = self._request(
            "POST",
            "/interactive/orders",
            token=self.interactive_token,
            data=json.dumps(body),
        )
        return payload.get("result") or payload

    def cancel_order(self, app_order_id: str | int, order_unique_identifier: str = "") -> dict:
        if not self.interactive_token:
            raise JainamAPIError("Not logged in")
        body: dict[str, Any] = {
            "appOrderID": int(app_order_id),
            "orderUniqueIdentifier": order_unique_identifier or str(app_order_id),
        }
        cid = self._client_id_for_orders()
        if cid:
            body["clientID"] = cid
        payload = self._request(
            "DELETE",
            "/interactive/orders",
            token=self.interactive_token,
            params=body,
        )
        return payload.get("result") or payload

    def modify_to_market(self, app_order_id: str | int, quantity: int) -> dict:
        if not self.interactive_token:
            raise JainamAPIError("Not logged in")
        body: dict[str, Any] = {
            "appOrderID": int(app_order_id),
            "modifiedProductType": "MIS",
            "modifiedOrderType": "MARKET",
            "modifiedOrderQuantity": int(quantity),
            "modifiedDisclosedQuantity": 0,
            "modifiedLimitPrice": 0,
            "modifiedStopPrice": 0,
            "modifiedTimeInForce": "DAY",
            "orderUniqueIdentifier": str(app_order_id),
        }
        cid = self._client_id_for_orders()
        if cid:
            body["clientID"] = cid
        payload = self._request(
            "PUT",
            "/interactive/orders",
            token=self.interactive_token,
            data=json.dumps(body),
        )
        return payload.get("result") or payload

    def get_order_book(self) -> list[dict]:
        if not self.interactive_token:
            self.interactive_login()
        # Dealer accounts use dealer-scoped book (single-login), not whole desk
        path = (
            "/interactive/orders"
            if self.is_investor_client
            else "/interactive/orders/dealerorderbook"
        )
        payload = self._request(
            "GET",
            path,
            token=self.interactive_token,
            params=self._client_params(),
        )
        result = payload.get("result") or []
        return result if isinstance(result, list) else []

    def get_order_history(self, app_order_id: str | int) -> list[dict]:
        if not self.interactive_token:
            raise JainamAPIError("Not logged in")
        params = {"appOrderID": int(app_order_id), **self._client_params()}
        payload = self._request(
            "GET",
            "/interactive/orders",
            token=self.interactive_token,
            params=params,
        )
        result = payload.get("result") or []
        return result if isinstance(result, list) else []

    def get_positions(self, day_or_net: str = "NetWise") -> dict:
        if not self.interactive_token:
            self.interactive_login()
        params = {"dayOrNet": day_or_net, **self._client_params()}
        path = (
            "/interactive/portfolio/positions"
            if self.is_investor_client
            else "/interactive/portfolio/dealerpositions"
        )
        payload = self._request(
            "GET",
            path,
            token=self.interactive_token,
            params=params,
        )
        return payload.get("result") or {}

    def get_balance(self) -> dict:
        if not self.interactive_token:
            self.interactive_login()
        payload = self._request(
            "GET",
            "/interactive/user/balance",
            token=self.interactive_token,
            params=self._balance_params(),
        )
        return payload.get("result") or {}


class JainamBroker:
    """Broker adapter implementing the same surface as SimulatorBroker for the engine."""

    def __init__(self, client: JainamXTSClient | None = None) -> None:
        self.client = client or JainamXTSClient()
        self._lock = threading.RLock()
        self.orders: dict[str, Order] = {}
        self.positions: dict[str, Position] = {}
        # map trading_symbol -> exchangeInstrumentID
        self.instrument_ids: dict[str, int] = {}
        self._pos_cache: list[Position] | None = None
        self._pos_cache_at: float = 0.0
        self._pos_cache_ttl: float = 0.45  # seconds — rapid Buy/Sell reuse

    def register_instrument(self, trading_symbol: str, exchange_instrument_id: int) -> None:
        self.instrument_ids[trading_symbol] = int(exchange_instrument_id)

    def place_order(self, order: Order, wait_fill: bool = True) -> Order:
        from app.market.qty_rules import infer_underlying, normalize_order_qty

        with self._lock:
            iid = self.instrument_ids.get(order.trading_symbol)
            if iid is None:
                try:
                    iid = int(order.trading_symbol)
                except ValueError:
                    order.status = OrderStatus.REJECTED
                    order.message = f"No exchangeInstrumentID for {order.trading_symbol}"
                    self.orders[order.id] = order
                    return order

            lot, freeze, slices = normalize_order_qty(
                order.qty,
                symbol=infer_underlying(order.trading_symbol),
                trading_symbol=order.trading_symbol,
                exchange_instrument_id=int(iid),
            )
            if not slices:
                order.status = OrderStatus.REJECTED
                order.message = (
                    f"Qty {order.qty} not a multiple of lot size {lot} "
                    f"(freeze={freeze})"
                )
                self.orders[order.id] = order
                return order
            iid_i = int(iid)

        if len(slices) == 1:
            order.qty = slices[0]
            return self._place_single(order, iid_i, wait_fill=wait_fill)

        # Auto-slice above freeze qty into lot-legal child orders
        parent_id = order.id
        filled_total = 0
        avg_sum = 0.0
        messages: list[str] = []
        last_status = OrderStatus.REJECTED
        for i, sq in enumerate(slices):
            child = order.model_copy(deep=True)
            child.id = f"{parent_id}-s{i}"
            child.qty = sq
            child.filled_qty = 0
            child.avg_price = None
            child.status = OrderStatus.PENDING
            child.message = ""
            placed = self._place_single(child, iid_i, wait_fill=wait_fill)
            messages.append(f"{sq}:{placed.status.value}:{placed.message}")
            last_status = placed.status
            if placed.status == OrderStatus.COMPLETE and placed.filled_qty > 0:
                filled_total += placed.filled_qty
                avg_sum += (placed.avg_price or 0) * placed.filled_qty
            elif placed.status == OrderStatus.REJECTED and filled_total <= 0:
                order.status = OrderStatus.REJECTED
                order.message = (
                    f"Slice rejected (lot={lot} freeze={freeze}): {placed.message}"
                )
                order.qty = sum(slices)
                with self._lock:
                    self.orders[order.id] = order
                return order
            elif placed.status == OrderStatus.REJECTED:
                break
            elif not wait_fill and placed.status != OrderStatus.REJECTED:
                # Ack-only path: count slice as accepted qty
                filled_total += sq
            else:
                # stop placing further slices on non-complete when waiting for fills
                if wait_fill:
                    break

        order.qty = sum(slices)
        order.filled_qty = filled_total if wait_fill else (filled_total if filled_total else 0)
        order.avg_price = (avg_sum / filled_total) if wait_fill and filled_total else None
        if not wait_fill and last_status != OrderStatus.REJECTED:
            order.status = OrderStatus.OPEN
            order.filled_qty = 0
        elif filled_total >= order.qty:
            order.status = OrderStatus.COMPLETE
        elif filled_total > 0:
            order.status = OrderStatus.PARTIAL
        else:
            order.status = last_status
        order.message = (
            f"Sliced {len(slices)}x (lot={lot} freeze≤{freeze}): "
            + "; ".join(messages)
        )
        order.updated_at = datetime.utcnow()
        with self._lock:
            self.orders[order.id] = order
        return order

    def _place_single(self, order: Order, iid: int, wait_fill: bool = True) -> Order:
        """Place one gateway order. Does not hold the broker lock during HTTP."""
        # Preserve stable client idempotency key before AppOrderID overwrite
        if not order.client_order_id:
            order.client_order_id = order.id
        client_key = order.client_order_id
        try:
            result = self.client.place_order(
                exchange_segment=EXCHANGE_SEGMENT.get(order.exchange, order.exchange.value),
                exchange_instrument_id=iid,
                product_type=order.product.value,
                order_type=ORDER_TYPE_MAP.get(order.order_type, "Market"),
                order_side=order.transaction.value,
                quantity=order.qty,
                limit_price=order.price or 0,
                stop_price=order.trigger_price or 0,
                order_unique_identifier=client_key,
            )
        except JainamAPIError as exc:
            order.status = OrderStatus.REJECTED
            order.message = str(exc)
            order.updated_at = datetime.utcnow()
            with self._lock:
                self.orders[order.id] = order
            return order

        app_id = (
            result.get("AppOrderID")
            or result.get("appOrderID")
            or (result.get("result") or {}).get("AppOrderID")
        )
        order.message = f"Placed AppOrderID={app_id}"
        order.status = OrderStatus.OPEN
        if app_id:
            order.app_order_id = str(app_id)
            order.id = str(app_id)
        order.updated_at = datetime.utcnow()
        with self._lock:
            self.orders[order.id] = order
            if client_key:
                self.orders[client_key] = order

        if not wait_fill:
            self.invalidate_positions_cache()
            return order

        # Poll for fill — market orders can sit OPEN briefly before COMPLETE
        deadline = time.monotonic() + 4.0
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            try:
                hist = self.client.get_order_history(order.id)
                self._apply_history(order, hist)
                last_err = None
            except Exception as exc:
                last_err = exc
                logger.warning("Order history poll failed: %s", exc)
            if order.status in (
                OrderStatus.COMPLETE,
                OrderStatus.REJECTED,
                OrderStatus.CANCELLED,
            ):
                break
            if (
                order.status == OrderStatus.PARTIAL
                and order.filled_qty
                and order.filled_qty >= order.qty
            ):
                order.status = OrderStatus.COMPLETE
                break
            time.sleep(0.25)
        if last_err and order.status == OrderStatus.OPEN:
            order.message = (order.message or "") + f" | history poll: {last_err}"

        if order.status == OrderStatus.COMPLETE:
            with self._lock:
                self._update_position(order)
        self.invalidate_positions_cache()
        return order

    def _place_single_locked(self, order: Order, iid: int) -> Order:
        """Back-compat wrapper."""
        return self._place_single(order, iid, wait_fill=True)

    def _apply_history(self, order: Order, hist: list[dict]) -> None:
        if not hist:
            return
        # take last status
        last = hist[-1] if isinstance(hist, list) else hist
        status = (
            last.get("OrderStatus")
            or last.get("Status")
            or last.get("orderStatus")
            or ""
        ).upper()
        avg = float(last.get("OrderAverageTradedPrice") or last.get("AveragePrice") or 0)
        qty = int(last.get("OrderQuantity") or order.qty or 0)
        cum = int(
            last.get("CumulativeQuantity")
            or last.get("FilledShares")
            or last.get("FilledQuantity")
            or 0
        )
        if "REJECT" in status:
            order.status = OrderStatus.REJECTED
            order.message = last.get("CancelRejectReason") or last.get("RejectReason") or status
        elif "CANCEL" in status:
            order.status = OrderStatus.CANCELLED
        elif "COMPLETE" in status or "FILLED" in status:
            order.status = OrderStatus.COMPLETE
            order.filled_qty = cum or qty
            order.avg_price = avg or order.price or 0
        elif "PARTIAL" in status:
            order.status = OrderStatus.PARTIAL
            order.filled_qty = cum
            order.avg_price = avg
            if cum >= qty > 0:
                order.status = OrderStatus.COMPLETE
        else:
            order.status = OrderStatus.OPEN
            if cum > 0:
                order.filled_qty = cum
                order.avg_price = avg
                if cum >= qty > 0:
                    order.status = OrderStatus.COMPLETE

    def _pos_key(self, order: Order) -> str:
        return f"{order.portfolio_id}:{order.leg_id}:{order.trading_symbol}"

    def _update_position(self, order: Order) -> None:
        key = self._pos_key(order)
        pos = self.positions.get(key)
        if order.is_exit:
            if not pos:
                return
            pos.qty = max(0, pos.qty - order.filled_qty)
            if pos.qty == 0:
                del self.positions[key]
            else:
                self.positions[key] = pos
            return
        if not pos:
            self.positions[key] = Position(
                portfolio_id=order.portfolio_id,
                portfolio_name=order.portfolio_name,
                leg_id=order.leg_id,
                exchange=order.exchange,
                trading_symbol=order.trading_symbol,
                option_type=order.option_type,
                product=order.product,
                transaction=order.transaction,
                qty=order.filled_qty or order.qty,
                avg_price=order.avg_price or 0.0,
                ltp=order.avg_price or 0.0,
                strategy_tag=order.strategy_tag,
            )
            return
        total = pos.qty + (order.filled_qty or order.qty)
        pos.avg_price = (
            (pos.avg_price * pos.qty) + ((order.avg_price or 0) * (order.filled_qty or order.qty))
        ) / max(total, 1)
        pos.qty = total
        self.positions[key] = pos

    def cancel_order(self, order_id: str) -> Optional[Order]:
        with self._lock:
            try:
                self.client.cancel_order(order_id)
            except JainamAPIError as exc:
                order = self.orders.get(order_id)
                if order:
                    order.message = str(exc)
                return order
            order = self.orders.get(order_id)
            if order:
                order.status = OrderStatus.CANCELLED
                order.updated_at = datetime.utcnow()
            return order

    def get_order(self, order_id: str) -> Optional[Order]:
        """Return local order; refresh fill status from Jainam history when still open."""
        with self._lock:
            order = self.orders.get(order_id)
            if order is None:
                for o in self.orders.values():
                    if getattr(o, "client_order_id", None) == order_id or getattr(
                        o, "app_order_id", None
                    ) == order_id:
                        order = o
                        break
        if order is None:
            return None
        if order.status in (
            OrderStatus.COMPLETE,
            OrderStatus.REJECTED,
            OrderStatus.CANCELLED,
        ):
            return order
        try:
            hist = self.client.get_order_history(order.app_order_id or order.id)
            self._apply_history(order, hist)
            with self._lock:
                self.orders[order.id] = order
                if order.client_order_id:
                    self.orders[order.client_order_id] = order
        except Exception as exc:
            logger.debug("get_order refresh %s: %s", order_id, exc)
        return order

    def modify_to_market(self, order_id: str) -> Optional[Order]:
        with self._lock:
            order = self.orders.get(order_id)
            qty = order.qty if order else 0
            try:
                self.client.modify_to_market(order_id, qty or 1)
            except JainamAPIError as exc:
                if order:
                    order.message = str(exc)
                return order
            if order:
                order.order_type = OrderType.MARKET
                order.message = "Modified to MARKET"
            return order

    def list_orders(self, portfolio_id: str | None = None) -> list[Order]:
        # Prefer live broker book, merge with local
        try:
            book = self.client.get_order_book()
            live: list[Order] = []
            for row in book:
                oid = str(
                    row.get("AppOrderID")
                    or row.get("appOrderID")
                    or row.get("OrderID")
                    or ""
                ).strip()
                if not oid:
                    # Deterministic fallback — avoid uuid churn every poll
                    oid = (
                        f"{row.get('TradingSymbol','')}-"
                        f"{row.get('OrderUniqueIdentifier') or row.get('ExchangeOrderID') or ''}-"
                        f"{row.get('OrderGeneratedDateTime') or row.get('ExchangeTransactTime') or ''}"
                    ).strip("-") or "unknown"
                side = (row.get("OrderSide") or row.get("TransactionType") or "BUY").upper()
                status_raw = (row.get("OrderStatus") or "").upper()
                st = OrderStatus.OPEN
                if "COMPLETE" in status_raw or "FILLED" in status_raw:
                    st = OrderStatus.COMPLETE
                elif "REJECT" in status_raw:
                    st = OrderStatus.REJECTED
                elif "CANCEL" in status_raw:
                    st = OrderStatus.CANCELLED
                elif "PARTIAL" in status_raw:
                    st = OrderStatus.PARTIAL
                placed = self._parse_broker_time(
                    row.get("ExchangeTransactTime")
                    or row.get("OrderGeneratedDateTime")
                    or row.get("LastUpdateDateTime")
                    or row.get("OrderDateTime")
                )
                live.append(
                    Order(
                        id=oid,
                        portfolio_id=portfolio_id or "",
                        portfolio_name=row.get("TradingSymbol") or "",
                        leg_id=0,
                        exchange=Exchange.NSEFO
                        if "NSE" in str(row.get("ExchangeSegment", "NSEFO"))
                        else Exchange.BSEFO,
                        trading_symbol=str(row.get("TradingSymbol") or ""),
                        transaction=TransactionType.BUY
                        if side.startswith("B")
                        else TransactionType.SELL,
                        option_type=OptionType.CE,
                        product=Product.MIS
                        if row.get("ProductType") == "MIS"
                        else Product.NRML,
                        order_type=OrderType.MARKET,
                        qty=int(row.get("OrderQuantity") or 0),
                        filled_qty=int(row.get("CumulativeQuantity") or 0),
                        avg_price=float(row.get("OrderAverageTradedPrice") or 0),
                        status=st,
                        message=status_raw,
                        placed_at=placed,
                        updated_at=placed,
                    )
                )
            if portfolio_id:
                local = [o for o in self.orders.values() if o.portfolio_id == portfolio_id]
                return local or live
            return live or list(self.orders.values())
        except Exception as exc:
            logger.warning("Live order book fetch failed: %s", exc)
            orders = list(self.orders.values())
            if portfolio_id:
                orders = [o for o in orders if o.portfolio_id == portfolio_id]
            return orders

    @staticmethod
    def _parse_broker_time(raw) -> datetime:
        if raw is None or raw == "":
            return datetime.utcnow()
        if isinstance(raw, datetime):
            return raw
        s = str(raw).strip()
        for fmt in (
            "%d-%b-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M:%S",
            "%Y-%m-%d %H:%M:%S",
            "%d/%m/%Y %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%d-%b-%Y %H:%M:%S.%f",
        ):
            try:
                return datetime.strptime(s[:26], fmt)
            except ValueError:
                continue
        try:
            # epoch ms / s
            n = float(s)
            if n > 1e12:
                n /= 1000.0
            if n > 1e9:
                return datetime.utcfromtimestamp(n)
        except Exception:
            pass
        return datetime.utcnow()

    def invalidate_positions_cache(self) -> None:
        self._pos_cache = None
        self._pos_cache_at = 0.0

    @staticmethod
    def _row_float(row: dict, *keys: str) -> float:
        for k in keys:
            if k in row and row[k] is not None and row[k] != "":
                try:
                    return float(row[k])
                except (TypeError, ValueError):
                    continue
        return 0.0

    def list_positions(self, portfolio_id: str | None = None, *, use_cache: bool = True) -> list[Position]:
        import time as _time

        now = _time.monotonic()
        if (
            use_cache
            and self._pos_cache is not None
            and (now - self._pos_cache_at) < self._pos_cache_ttl
        ):
            out = self._pos_cache
            if portfolio_id:
                return [p for p in out if p.portfolio_id == portfolio_id]
            return list(out)

        try:
            raw = self.client.get_positions("NetWise")
            rows = []
            if isinstance(raw, dict):
                rows = raw.get("positionList") or raw.get("positions") or []
                if not rows:
                    for v in raw.values():
                        if isinstance(v, list):
                            rows = v
                            break
            elif isinstance(raw, list):
                rows = raw
            out: list[Position] = []
            for row in rows:
                try:
                    qty = int(float(row.get("Quantity") or row.get("NetQuantity") or 0))
                except Exception:
                    qty = 0
                unreal = self._row_float(row, "UnrealizedMTM")
                real = self._row_float(row, "RealizedMTM")
                mtm = self._row_float(row, "MTM")
                # Broker net day PnL = unrealized + realized (not MTM alone)
                pnl = unreal + real
                if pnl == 0.0 and mtm != 0.0:
                    pnl = mtm
                # Keep flat (qty=0) rows when they still carry realized PnL
                if qty == 0 and abs(pnl) < 1e-9 and abs(real) < 1e-9:
                    continue
                txn = TransactionType.BUY if qty >= 0 else TransactionType.SELL
                if qty == 0:
                    # Infer side from buy/sell amounts if available
                    buy_qty = self._row_float(row, "BuyQuantity", "BuyQty")
                    sell_qty = self._row_float(row, "SellQuantity", "SellQty")
                    if sell_qty > buy_qty:
                        txn = TransactionType.SELL
                    else:
                        txn = TransactionType.BUY
                buy_avg = self._row_float(row, "BuyAveragePrice", "ActualBuyAveragePrice")
                sell_avg = self._row_float(row, "SellAveragePrice", "ActualSellAveragePrice")
                avg = buy_avg if (qty > 0 or txn == TransactionType.BUY) else sell_avg
                if not avg:
                    avg = self._row_float(row, "AverageTradedPrice", "BEP")
                tsym = str(row.get("TradingSymbol") or "")
                opt = OptionType.CE if " CE" in f" {tsym}" or tsym.endswith("CE") else OptionType.PE
                if " PE" in f" {tsym}" or tsym.endswith("PE"):
                    opt = OptionType.PE
                elif " CE" in f" {tsym}" or tsym.endswith("CE"):
                    opt = OptionType.CE
                seg = str(row.get("ExchangeSegment") or "NSEFO")
                raw_iid = row.get("ExchangeInstrumentId") or row.get("ExchangeInstrumentID")
                try:
                    iid = int(raw_iid) if raw_iid not in (None, "", 0, "0") else None
                except Exception:
                    iid = None
                if iid:
                    self.register_instrument(tsym, iid)
                exch = Exchange.NSEFO if "NSE" in seg else Exchange.BSEFO
                product = Product.MIS if row.get("ProductType") == "MIS" else Product.NRML
                stable_id = f"{exch.value}:{iid or tsym}:{product.value}"
                out.append(
                    Position(
                        id=stable_id,
                        portfolio_id=portfolio_id or "LIVE",
                        portfolio_name=tsym,
                        leg_id=0,
                        exchange=exch,
                        trading_symbol=tsym,
                        option_type=opt,
                        product=product,
                        transaction=txn,
                        qty=abs(qty),
                        avg_price=avg,
                        ltp=self._row_float(row, "LTP", "LastTradedPrice"),
                        pnl=pnl,
                        unrealized_pnl=unreal,
                        realized_pnl=real,
                        mtm=mtm,
                        exchange_instrument_id=iid,
                    )
                )
            # Tick-by-tick enrich: watch every position instrument on the ~700ms
            # live feed, prefer feed LTP over the broker snapshot (dealerpositions
            # LTP is often stale or 0), and recompute unrealized MTM live.
            if out:
                try:
                    from app.market.live_feed import live_market

                    watch = [
                        {
                            "exchangeSegment": SEGMENT_CODE.get(p.exchange, 2),
                            "exchangeInstrumentID": p.exchange_instrument_id,
                            "tradingSymbol": p.trading_symbol,
                        }
                        for p in out
                        if p.exchange_instrument_id
                    ]
                    if watch:
                        live_market.watch_instruments(watch)
                    for p in out:
                        q = None
                        if p.exchange_instrument_id:
                            q = live_market.quote_by_id(p.exchange_instrument_id)
                        if (not q or not q.ltp) and not p.ltp:
                            q = live_market.quote(p.trading_symbol)
                        if q and q.ltp:
                            p.ltp = q.ltp
                        if p.qty and p.avg_price and p.ltp:
                            mult = 1 if p.transaction == TransactionType.BUY else -1
                            live_unreal = (p.ltp - p.avg_price) * p.qty * mult
                            p.unrealized_pnl = live_unreal
                            p.pnl = live_unreal + (p.realized_pnl or 0.0)
                except Exception:
                    pass
            self._pos_cache = out
            self._pos_cache_at = now
            # NetWise often drops flat day books — fall back to DayWise so realized PnL remains visible
            if not out:
                try:
                    day_raw = self.client.get_positions("DayWise")
                    day_out = self._parse_position_rows(day_raw, portfolio_id=portfolio_id)
                    if day_out:
                        out = day_out
                        self._pos_cache = out
                        self._pos_cache_at = now
                except Exception as exc:
                    logger.warning("DayWise positions fallback failed: %s", exc)
            if portfolio_id:
                return [p for p in out if p.portfolio_id == portfolio_id]
            return list(out)
        except Exception as exc:
            logger.warning("Live positions fetch failed: %s", exc)
        positions = list(self.positions.values())
        if portfolio_id:
            positions = [p for p in positions if p.portfolio_id == portfolio_id]
        return positions

    def _parse_position_rows(self, raw, *, portfolio_id: str | None = None) -> list[Position]:
        rows = []
        if isinstance(raw, dict):
            rows = raw.get("positionList") or raw.get("positions") or []
            if not rows:
                for v in raw.values():
                    if isinstance(v, list):
                        rows = v
                        break
        elif isinstance(raw, list):
            rows = raw
        out: list[Position] = []
        for row in rows:
            try:
                qty = int(float(row.get("Quantity") or row.get("NetQuantity") or 0))
            except Exception:
                qty = 0
            unreal = self._row_float(row, "UnrealizedMTM")
            real = self._row_float(row, "RealizedMTM")
            mtm = self._row_float(row, "MTM")
            pnl = unreal + real
            if pnl == 0.0 and mtm != 0.0:
                pnl = mtm
            if qty == 0 and abs(pnl) < 1e-9 and abs(real) < 1e-9:
                continue
            txn = TransactionType.BUY if qty >= 0 else TransactionType.SELL
            if qty == 0:
                buy_qty = self._row_float(row, "BuyQuantity", "BuyQty")
                sell_qty = self._row_float(row, "SellQuantity", "SellQty")
                if sell_qty > buy_qty:
                    txn = TransactionType.SELL
                else:
                    txn = TransactionType.BUY
            buy_avg = self._row_float(row, "BuyAveragePrice", "ActualBuyAveragePrice")
            sell_avg = self._row_float(row, "SellAveragePrice", "ActualSellAveragePrice")
            avg = buy_avg if (qty > 0 or txn == TransactionType.BUY) else sell_avg
            if not avg:
                avg = self._row_float(row, "AverageTradedPrice", "BEP")
            tsym = str(row.get("TradingSymbol") or "")
            opt = OptionType.CE if " CE" in f" {tsym}" or tsym.endswith("CE") else OptionType.PE
            if " PE" in f" {tsym}" or tsym.endswith("PE"):
                opt = OptionType.PE
            elif " CE" in f" {tsym}" or tsym.endswith("CE"):
                opt = OptionType.CE
            seg = str(row.get("ExchangeSegment") or "NSEFO")
            raw_iid = row.get("ExchangeInstrumentId") or row.get("ExchangeInstrumentID")
            try:
                iid = int(raw_iid) if raw_iid not in (None, "", 0, "0") else None
            except Exception:
                iid = None
            if iid:
                self.register_instrument(tsym, iid)
            exch = Exchange.NSEFO if "NSE" in seg else Exchange.BSEFO
            product = Product.MIS if row.get("ProductType") == "MIS" else Product.NRML
            stable_id = f"{exch.value}:{iid or tsym}:{product.value}"
            out.append(
                Position(
                    id=stable_id,
                    portfolio_id=portfolio_id or "LIVE",
                    portfolio_name=tsym,
                    leg_id=0,
                    exchange=exch,
                    trading_symbol=tsym,
                    option_type=opt,
                    product=product,
                    transaction=txn,
                    qty=abs(qty),
                    avg_price=avg,
                    ltp=self._row_float(row, "LTP", "LastTradedPrice"),
                    pnl=pnl,
                    unrealized_pnl=unreal,
                    realized_pnl=real,
                    mtm=mtm,
                    exchange_instrument_id=iid,
                )
            )
        return out

    def day_pnl_from_order_book(self) -> dict:
        """Realized day PnL from COMPLETE fills when NetWise/RMS MTM is empty.

        For each symbol, matched_qty = min(buy_qty, sell_qty) and
        matched_pnl = (sell_avg - buy_avg) * matched_qty.
        Remaining net qty is reported as open inventory (not marked here).
        """
        from collections import defaultdict

        books: dict[str, dict] = defaultdict(
            lambda: {
                "buy_qty": 0.0,
                "buy_val": 0.0,
                "sell_qty": 0.0,
                "sell_val": 0.0,
                "orders": 0,
            }
        )
        try:
            orders = self.list_orders()
        except Exception as exc:
            logger.warning("day_pnl order book failed: %s", exc)
            orders = []
        complete = 0
        for order in orders:
            status = str(getattr(order.status, "value", order.status) or "").upper()
            if status != "COMPLETE":
                continue
            qty = float(order.filled_qty or order.qty or 0)
            px = float(order.avg_price or 0)
            if qty <= 0:
                continue
            sym = order.trading_symbol or "?"
            side = str(getattr(order.transaction, "value", order.transaction) or "").upper()
            b = books[sym]
            b["orders"] += 1
            complete += 1
            if side == "BUY":
                b["buy_qty"] += qty
                b["buy_val"] += qty * px
            elif side == "SELL":
                b["sell_qty"] += qty
                b["sell_val"] += qty * px

        realized = 0.0
        open_notional = 0.0
        symbols = []
        for sym, b in books.items():
            buy_avg = (b["buy_val"] / b["buy_qty"]) if b["buy_qty"] else 0.0
            sell_avg = (b["sell_val"] / b["sell_qty"]) if b["sell_qty"] else 0.0
            matched = min(b["buy_qty"], b["sell_qty"])
            matched_pnl = (sell_avg - buy_avg) * matched if matched else 0.0
            net_qty = b["buy_qty"] - b["sell_qty"]
            realized += matched_pnl
            if abs(net_qty) > 1e-9:
                # leftover inventory cost (not MTM)
                if net_qty > 0:
                    open_notional += net_qty * buy_avg
                else:
                    open_notional += abs(net_qty) * sell_avg
            symbols.append(
                {
                    "trading_symbol": sym,
                    "buy_qty": b["buy_qty"],
                    "sell_qty": b["sell_qty"],
                    "net_qty": net_qty,
                    "matched_qty": matched,
                    "matched_pnl": round(matched_pnl, 2),
                    "buy_avg": round(buy_avg, 4),
                    "sell_avg": round(sell_avg, 4),
                    "orders": b["orders"],
                }
            )
        symbols.sort(key=lambda r: abs(r["matched_pnl"]), reverse=True)
        return {
            "source": "order_book_matched",
            "realized_pnl": round(realized, 2),
            "open_inventory_notional": round(open_notional, 2),
            "complete_orders": complete,
            "symbols": len(symbols),
            "top": symbols[:30],
        }

    def live_day_pnl(self) -> dict:
        """Best-effort LIVE day PnL: positions → DayWise → order-book matched fills."""
        pos_pnl = 0.0
        pos_u = 0.0
        pos_r = 0.0
        positions = self.list_positions(use_cache=False)
        # If NetWise is empty (all flat), try DayWise which often still carries realized
        if not positions:
            try:
                day_raw = self.client.get_positions("DayWise")
                day_rows = self._parse_position_rows(day_raw)
                if day_rows:
                    positions = day_rows
                    self._pos_cache = day_rows
                    import time as _time

                    self._pos_cache_at = _time.monotonic()
            except Exception as exc:
                logger.warning("DayWise positions failed: %s", exc)
        for p in positions:
            pos_pnl += float(p.pnl or 0)
            pos_u += float(p.unrealized_pnl or 0)
            pos_r += float(p.realized_pnl or 0)
        book = self.day_pnl_from_order_book()
        # Prefer broker position MTM when present; else matched fill PnL
        if positions and abs(pos_pnl) > 1e-9:
            net = round(pos_pnl, 2)
            source = "positions"
        elif abs(book.get("realized_pnl") or 0) > 1e-9:
            net = float(book["realized_pnl"])
            source = "order_book_matched"
        else:
            net = round(pos_pnl, 2)
            source = "positions_empty"
        return {
            "net_pnl": net,
            "unrealized_pnl": round(pos_u, 2),
            "realized_pnl": round(pos_r, 2) if source == "positions" else book.get("realized_pnl"),
            "source": source,
            "position_count": len(positions),
            "order_book": book,
        }

    def has_open_position(self, portfolio_id: str, leg_id: int, trading_symbol: str) -> bool:
        key = f"{portfolio_id}:{leg_id}:{trading_symbol}"
        with self._lock:
            if key in self.positions and self.positions[key].qty > 0:
                return True
        # fall back to broker positions
        for p in self.list_positions(portfolio_id):
            if p.trading_symbol == trading_symbol and p.qty > 0:
                return True
        return False

    def _resolve_part_qty(self, open_qty: int, value: str, action: str, lot_size: int = 1) -> int:
        from app.market.qty_rules import align_qty

        lot = max(1, int(lot_size or 1))
        raw = (value or "").strip()
        if raw.endswith("%"):
            pct = float(raw[:-1] or 0)
            qty = int(round(open_qty * pct / 100.0))
        else:
            # Absolute qty in shares; also accept lot-count if tiny vs open_qty
            qty = int(float(raw or 0))
        qty = align_qty(qty, lot)
        if action == "exit":
            open_aligned = align_qty(open_qty, lot) or open_qty
            return max(0, min(open_aligned, qty))
        return max(0, qty)

    def adjust_live_position(
        self,
        *,
        trading_symbol: str,
        action: str,
        value: str,
        exchange: str = "NSEFO",
        exchange_instrument_id: int | None = None,
        transaction: str = "BUY",
        product: str = "NRML",
    ) -> dict:
        """part_exit / part_entry / squareoff against live Jainam net position."""
        from app.market.qty_rules import align_qty, infer_underlying, resolve_lot_and_freeze

        positions = self.list_positions()
        pos = next((p for p in positions if p.trading_symbol == trading_symbol), None)
        if not pos and exchange_instrument_id:
            pos = next(
                (p for p in positions if p.exchange_instrument_id == exchange_instrument_id),
                None,
            )
        if not pos:
            raise JainamAPIError(f"No open position for {trading_symbol}")

        iid = exchange_instrument_id or pos.exchange_instrument_id
        if not iid:
            iid = self.instrument_ids.get(trading_symbol)
        if not iid:
            raise JainamAPIError(f"Missing exchangeInstrumentID for {trading_symbol}")

        self.register_instrument(trading_symbol, int(iid))
        lot, _freeze = resolve_lot_and_freeze(
            infer_underlying(trading_symbol),
            trading_symbol=trading_symbol,
            exchange_instrument_id=int(iid),
        )
        open_qty = align_qty(abs(int(pos.qty)), lot) or abs(int(pos.qty))
        if action == "squareoff":
            qty = open_qty
            side = "SELL" if pos.transaction == TransactionType.BUY else "BUY"
        elif action == "part_exit":
            qty = self._resolve_part_qty(open_qty, value, "exit", lot)
            side = "SELL" if pos.transaction == TransactionType.BUY else "BUY"
        elif action == "part_entry":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = pos.transaction.value
        elif action == "buy":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = "BUY"
        elif action == "sell":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = "SELL"
        else:
            raise JainamAPIError(f"Unknown action {action}")
        if qty <= 0:
            raise JainamAPIError(
                f"Quantity resolved to 0 (lot={lot}; value={value!r}; open={open_qty})"
            )

        order = Order(
            portfolio_id=pos.portfolio_id or "LIVE",
            portfolio_name=pos.portfolio_name,
            leg_id=0,
            exchange=pos.exchange,
            trading_symbol=trading_symbol,
            transaction=TransactionType.BUY if side == "BUY" else TransactionType.SELL,
            option_type=pos.option_type,
            product=pos.product,
            order_type=OrderType.MARKET,
            qty=qty,
            is_exit=action in ("part_exit", "squareoff")
            or (
                (action == "sell" and pos.transaction == TransactionType.BUY)
                or (action == "buy" and pos.transaction == TransactionType.SELL)
            ),
        )
        placed = self.place_order(order, wait_fill=False)
        try:
            from app.engine.portfolio_engine import engine

            engine.watch_orphan_order(placed)
        except Exception:
            pass
        return {
            "ok": placed.status != OrderStatus.REJECTED,
            "order": placed.model_dump(mode="json"),
            "action": action,
            "qty": placed.filled_qty or qty,
            "side": side,
            "lot_size": lot,
            "slices": getattr(placed, "message", ""),
        }

    def compute_roll_plan(
        self,
        *,
        trading_symbol: str,
        value: str = "100%",
        option_type: str | None = None,
        strike: float | None = None,
        expiry: str | None = None,
        roll_mode: str = "next_expiry",
        steps: int = 1,
    ) -> dict:
        """Compute roll target strike/expiry/qty without placing orders."""
        from datetime import date as date_cls
        import re

        from app.market.instruments import UNDERLYINGS
        from app.market.live_feed import live_market
        from app.market.live_instruments import live_instruments
        from app.market.greeks import atm_strike, round_to_strike

        positions = self.list_positions()
        pos = next((p for p in positions if p.trading_symbol == trading_symbol), None)
        if not pos:
            raise JainamAPIError(f"No open position for {trading_symbol}")

        m = re.match(
            r"^([A-Z0-9]+)\s+(\d{1,2}[A-Z]{3}\d{4})\s+(CE|PE)\s+(\d+(?:\.\d+)?)$",
            trading_symbol.strip().upper(),
        )
        if m:
            underlying, exp_s, opt, strike_s = m.groups()
            option_type = option_type or opt
            strike = strike if strike is not None else float(strike_s)
            try:
                cur_exp = datetime.strptime(exp_s, "%d%b%Y").date()
            except ValueError:
                cur_exp = date_cls.fromisoformat(expiry) if expiry else None
        else:
            underlying = trading_symbol.split()[0].upper()
            option_type = option_type or pos.option_type.value
            strike = strike if strike is not None else pos.strike
            cur_exp = date_cls.fromisoformat(expiry) if expiry else pos.expiry

        if strike is None:
            raise JainamAPIError("Strike required to roll")
        if not live_instruments.loaded:
            try:
                live_instruments.load()
            except Exception:
                pass

        mode = (roll_mode or "next_expiry").lower().strip()
        steps = max(1, min(5, int(steps or 1)))
        meta = UNDERLYINGS.get(underlying, {})
        step = float(meta.get("strike_step") or 50)
        spot = None
        try:
            spot = live_market.get_spot(underlying)
        except Exception:
            spot = None
        atm = atm_strike(spot, step) if spot else None

        if mode == "next_expiry":
            exps = live_instruments.expiries(underlying) if live_instruments.loaded else []
            next_exps = [e for e in exps if cur_exp is None or e > cur_exp]
            if not next_exps:
                raise JainamAPIError("No later expiry available to roll into")
            target_exp = next_exps[0]
            target_strike = float(strike)
        else:
            if cur_exp is None:
                raise JainamAPIError("Current expiry required for ATM roll")
            if spot is None:
                raise JainamAPIError(f"No spot for {underlying} to compute ATM roll")
            target_exp = cur_exp
            cur = float(strike)
            if abs(cur - atm) < step * 0.25:
                delta = 0 if mode == "closer_atm" else steps * step
                if option_type == "CE":
                    target_strike = atm + delta
                else:
                    target_strike = atm - delta
            elif cur > atm:
                target_strike = cur - steps * step if mode == "closer_atm" else cur + steps * step
            else:
                target_strike = cur + steps * step if mode == "closer_atm" else cur - steps * step
            target_strike = round_to_strike(target_strike, step)
            if target_strike == cur and mode == "closer_atm":
                target_strike = atm

        # qty from value percent / lots — always a lot multiple
        from app.market.qty_rules import align_qty, resolve_lot_and_freeze

        lot, _fr = resolve_lot_and_freeze(
            underlying,
            trading_symbol=trading_symbol,
            exchange_instrument_id=getattr(pos, "exchange_instrument_id", None),
        )
        abs_qty = align_qty(abs(int(pos.qty)), lot) or abs(int(pos.qty))
        v = (value or "100%").strip()
        if v.endswith("%"):
            pct = float(v[:-1] or 100)
            qty = align_qty(int(round(abs_qty * pct / 100.0)), lot) if abs_qty else 0
            if pct >= 100:
                qty = abs_qty
        else:
            qty = align_qty(max(1, int(float(v))), lot)
            qty = min(qty, abs_qty) if abs_qty else qty

        from_sym = trading_symbol
        to_sym = (
            f"{underlying} {target_exp.strftime('%d%b%Y').upper()} {option_type} {int(target_strike)}"
        )
        return {
            "ok": True,
            "dry_run": True,
            "from_symbol": from_sym,
            "to_symbol": to_sym,
            "from_strike": float(strike),
            "to_strike": float(target_strike),
            "from_expiry": cur_exp.isoformat() if cur_exp else None,
            "to_expiry": target_exp.isoformat(),
            "option_type": option_type,
            "underlying": underlying,
            "spot": spot,
            "atm": atm,
            "strike_step": step,
            "steps": steps,
            "roll_mode": mode,
            "qty": qty,
            "lot_size": lot,
            "position_qty": abs_qty,
            "value": value,
            "summary": (
                f"Roll {qty} qty · {from_sym} → {to_sym} "
                f"({mode}, {steps} step{'s' if steps != 1 else ''})"
            ),
        }

    def roll_live_position(
        self,
        *,
        trading_symbol: str,
        exchange_instrument_id: int | None = None,
        value: str = "100%",
        option_type: str | None = None,
        strike: float | None = None,
        expiry: str | None = None,
        roll_mode: str = "next_expiry",
        steps: int = 1,
        dry_run: bool = False,
    ) -> dict:
        """Roll: next expiry, or move strike closer/farther from ATM (same expiry)."""
        from datetime import date as date_cls

        from app.market.live_instruments import live_instruments

        plan = self.compute_roll_plan(
            trading_symbol=trading_symbol,
            value=value,
            option_type=option_type,
            strike=strike,
            expiry=expiry,
            roll_mode=roll_mode,
            steps=steps,
        )
        if dry_run:
            return plan

        positions = self.list_positions()
        pos = next((p for p in positions if p.trading_symbol == trading_symbol), None)
        if not pos:
            raise JainamAPIError(f"No open position for {trading_symbol}")

        mode = plan["roll_mode"]
        target_strike = plan["to_strike"]
        target_exp = date_cls.fromisoformat(plan["to_expiry"])
        option_type = plan["option_type"]
        underlying = plan["underlying"]
        qty = int(plan["qty"])

        # Exit current
        exit_res = self.adjust_live_position(
            trading_symbol=trading_symbol,
            action="part_exit" if value not in ("100%", "100") else "squareoff",
            value=value,
            exchange=pos.exchange.value,
            exchange_instrument_id=exchange_instrument_id or pos.exchange_instrument_id,
            transaction=pos.transaction.value,
            product=pos.product.value,
        )
        qty = int(exit_res.get("qty") or qty)
        if qty <= 0:
            raise JainamAPIError("Roll exit qty is 0")

        if not live_instruments.loaded:
            live_instruments.load()
        series = "OPTIDX" if pos.exchange == Exchange.NSEFO else "IO"
        resolved = self.client.resolve_option(
            symbol=underlying,
            expiry_date=target_exp.strftime("%d%b%Y"),
            option_type=option_type,
            strike_price=int(target_strike),
            exchange_segment=pos.exchange.value,
            series=series,
        )
        if not resolved:
            raise JainamAPIError(
                f"Could not resolve {underlying} {target_exp} {option_type} {int(target_strike)}"
            )
        info = resolved[0]
        new_iid = int(info.get("ExchangeInstrumentID") or info.get("exchangeInstrumentID"))
        new_sym = (
            info.get("DisplayName")
            or info.get("Description")
            or plan["to_symbol"]
        )
        self.register_instrument(new_sym, new_iid)
        entry = Order(
            portfolio_id="LIVE",
            portfolio_name=new_sym,
            leg_id=0,
            exchange=pos.exchange,
            trading_symbol=new_sym,
            transaction=pos.transaction,
            option_type=OptionType.CE if option_type == "CE" else OptionType.PE,
            product=pos.product,
            order_type=OrderType.MARKET,
            qty=qty,
            is_exit=False,
        )
        placed = self.place_order(entry, wait_fill=False)
        try:
            from app.engine.portfolio_engine import engine

            engine.watch_orphan_order(placed)
        except Exception:
            pass
        return {
            "ok": placed.status != OrderStatus.REJECTED,
            "exit": exit_res,
            "entry": placed.model_dump(mode="json"),
            "rolled_to": new_sym,
            "expiry": target_exp.isoformat(),
            "strike": target_strike,
            "roll_mode": mode,
            "qty": qty,
            "plan": plan,
        }


# Singleton client used across the app
jainam_client = JainamXTSClient()
jainam_broker = JainamBroker(jainam_client)