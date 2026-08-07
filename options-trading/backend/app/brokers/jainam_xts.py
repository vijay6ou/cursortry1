"""Jainam Symphony XTS Interactive + Binary Market Data client (live trading)."""

from __future__ import annotations

import json
import logging
import threading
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

EXCHANGE_SEGMENT = {
    Exchange.NSEFO: "NSEFO",
    Exchange.BSEFO: "BSEFO",
}

ORDER_TYPE_MAP = {
    OrderType.MARKET: "MARKET",
    OrderType.LIMIT: "LIMIT",
    OrderType.SL_LIMIT: "STOPLIMIT",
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
        self.interactive_token: Optional[str] = None
        self.market_token: Optional[str] = None
        self.user_id: Optional[str] = None
        self.is_investor_client: bool = True
        self.client_codes: list[str] = []
        self.interactive_logged_in: bool = False
        self.market_logged_in: bool = False
        self.last_error: Optional[str] = None
        self._verify = not self.settings.jainam_disable_ssl_verify

    @property
    def root(self) -> str:
        return self.settings.jainam_base_url.rstrip("/")

    @property
    def market_root_prefix(self) -> str:
        return f"/{self.settings.jainam_market_prefix.strip('/')}"

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self.settings.jainam_timeout_seconds,
            verify=self._verify,
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        token: Optional[str] = None,
        json_body: Any = None,
        params: Optional[dict] = None,
        data: Any = None,
    ) -> dict:
        url = path if path.startswith("http") else f"{self.root}{path}"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = token
        with self._client() as client:
            resp = client.request(
                method,
                url,
                headers=headers,
                json=json_body if data is None else None,
                content=data,
                params=params,
            )
        try:
            payload = resp.json()
        except Exception:
            raise JainamAPIError(
                f"Non-JSON response ({resp.status_code}): {resp.text[:300]}"
            )
        # XTS uses type true/false or success/error
        typ = payload.get("type")
        if typ in (False, "error") or (
            isinstance(typ, str) and typ.lower() == "error"
        ):
            desc = payload.get("description") or payload.get("message") or "API error"
            self.last_error = str(desc)
            raise JainamAPIError(str(desc), payload)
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
        logger.info(
            "Hostlookup OK uniqueKey=%s conn=%s",
            (self.unique_key or "")[:8] + "...",
            self.connection_string,
        )
        return result

    def interactive_login(self) -> dict:
        if not self.settings.interactive_ready():
            raise JainamAPIError(
                "Missing JAINAM_INTERACTIVE_APP_KEY / JAINAM_INTERACTIVE_SECRET_KEY"
            )
        if not self.unique_key:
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
        self.is_investor_client = bool(result.get("isInvestorClient", True))
        codes = result.get("clientCodes") or []
        if isinstance(codes, list):
            self.client_codes = [str(c) for c in codes]
        self.interactive_logged_in = bool(self.interactive_token)
        self.last_error = None
        logger.info(
            "Interactive login OK user=%s investor=%s",
            self.user_id,
            self.is_investor_client,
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

    def login_all(self) -> dict:
        with self._lock:
            interactive = self.interactive_login()
            market = self.market_login()
            return {
                "interactive": {
                    "userID": self.user_id,
                    "isInvestorClient": self.is_investor_client,
                    "clientCodes": self.client_codes,
                },
                "market": {"loggedIn": self.market_logged_in},
                "uniqueKeySet": bool(self.unique_key),
                "connectionString": self.connection_string,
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

    def _client_params(self) -> dict:
        params: dict[str, str] = {}
        if not self.is_investor_client:
            cid = self.settings.jainam_client_id or (
                self.client_codes[0] if self.client_codes else None
            )
            if cid:
                params["clientID"] = cid
        return params

    def _client_id_for_orders(self) -> Optional[str]:
        if self.is_investor_client:
            return None
        return self.settings.jainam_client_id or (
            self.client_codes[0] if self.client_codes else None
        )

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
        xts_message_code: int = 1502,
        publish_format: str = "JSON",
    ) -> dict:
        if not self.market_token:
            self.market_login()
        payload = self._request(
            "POST",
            f"{self.market_root_prefix}/instruments/quotes",
            token=self.market_token,
            data=json.dumps(
                {
                    "instruments": instruments,
                    "xtsMessageCode": xts_message_code,
                    "publishFormat": publish_format,
                }
            ),
        )
        return payload.get("result") or {}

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
        payload = self._request(
            "GET",
            "/interactive/orders",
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

    def get_positions(self, day_or_net: str = "DayWise") -> dict:
        if not self.interactive_token:
            self.interactive_login()
        params = {"dayOrNet": day_or_net, **self._client_params()}
        payload = self._request(
            "GET",
            "/interactive/portfolio/positions",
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
            params=self._client_params(),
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

    def register_instrument(self, trading_symbol: str, exchange_instrument_id: int) -> None:
        self.instrument_ids[trading_symbol] = int(exchange_instrument_id)

    def place_order(self, order: Order) -> Order:
        with self._lock:
            iid = self.instrument_ids.get(order.trading_symbol)
            if iid is None:
                # try parse from token if numeric
                try:
                    iid = int(order.trading_symbol)
                except ValueError:
                    order.status = OrderStatus.REJECTED
                    order.message = f"No exchangeInstrumentID for {order.trading_symbol}"
                    self.orders[order.id] = order
                    return order

            try:
                result = self.client.place_order(
                    exchange_segment=EXCHANGE_SEGMENT.get(order.exchange, order.exchange.value),
                    exchange_instrument_id=iid,
                    product_type=order.product.value,
                    order_type=ORDER_TYPE_MAP.get(order.order_type, "MARKET"),
                    order_side=order.transaction.value,
                    quantity=order.qty,
                    limit_price=order.price or 0,
                    stop_price=order.trigger_price or 0,
                    order_unique_identifier=order.id,
                )
            except JainamAPIError as exc:
                order.status = OrderStatus.REJECTED
                order.message = str(exc)
                order.updated_at = datetime.utcnow()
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
                order.id = str(app_id)
            order.updated_at = datetime.utcnow()
            self.orders[order.id] = order

            # Poll briefly for fill
            try:
                hist = self.client.get_order_history(order.id)
                self._apply_history(order, hist)
            except Exception as exc:
                logger.warning("Order history poll failed: %s", exc)

            if order.status == OrderStatus.COMPLETE:
                self._update_position(order)
            return order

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
        filled = int(
            last.get("OrderAverageTradedPrice")
            and last.get("CumulativeQuantity")
            or last.get("OrderQuantity")
            or 0
        )
        avg = float(last.get("OrderAverageTradedPrice") or 0)
        qty = int(last.get("OrderQuantity") or order.qty)
        cum = int(last.get("CumulativeQuantity") or last.get("FilledShares") or 0)
        if "REJECT" in status:
            order.status = OrderStatus.REJECTED
            order.message = last.get("CancelRejectReason") or status
        elif "CANCEL" in status:
            order.status = OrderStatus.CANCELLED
        elif "COMPLETE" in status or "FILLED" in status:
            order.status = OrderStatus.COMPLETE
            order.filled_qty = cum or qty
            order.avg_price = avg or order.price
        elif "PARTIAL" in status:
            order.status = OrderStatus.PARTIAL
            order.filled_qty = cum
            order.avg_price = avg
        else:
            order.status = OrderStatus.OPEN
            if cum > 0:
                order.filled_qty = cum
                order.avg_price = avg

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
                oid = str(row.get("AppOrderID") or row.get("appOrderID") or "")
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
                live.append(
                    Order(
                        id=oid or uuid4().hex[:12],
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
                    )
                )
            if portfolio_id:
                local = [o for o in self.orders.values() if o.portfolio_id == portfolio_id]
                return local or live
            return live or list(self.orders.values())
        except Exception:
            orders = list(self.orders.values())
            if portfolio_id:
                orders = [o for o in orders if o.portfolio_id == portfolio_id]
            return orders

    def list_positions(self, portfolio_id: str | None = None) -> list[Position]:
        try:
            raw = self.client.get_positions("DayWise")
            rows = []
            if isinstance(raw, dict):
                rows = raw.get("positionList") or raw.get("positions") or []
                if not rows:
                    # sometimes nested
                    for v in raw.values():
                        if isinstance(v, list):
                            rows = v
                            break
            elif isinstance(raw, list):
                rows = raw
            out: list[Position] = []
            for row in rows:
                qty = int(
                    row.get("Quantity")
                    or row.get("NetQuantity")
                    or row.get("OpenQuantity")
                    or 0
                )
                if qty == 0:
                    continue
                txn = TransactionType.BUY if qty > 0 else TransactionType.SELL
                out.append(
                    Position(
                        portfolio_id=portfolio_id or "",
                        portfolio_name=str(row.get("TradingSymbol") or ""),
                        leg_id=0,
                        exchange=Exchange.NSEFO
                        if "NSE" in str(row.get("ExchangeSegment", "NSEFO"))
                        else Exchange.BSEFO,
                        trading_symbol=str(row.get("TradingSymbol") or ""),
                        option_type=OptionType.CE
                        if "CE" in str(row.get("TradingSymbol") or "")
                        else OptionType.PE,
                        product=Product.MIS
                        if row.get("ProductType") == "MIS"
                        else Product.NRML,
                        transaction=txn,
                        qty=abs(qty),
                        avg_price=float(
                            row.get("AverageTradedPrice")
                            or row.get("SumAvgPrice")
                            or 0
                        ),
                        ltp=float(row.get("LTP") or row.get("LastTradedPrice") or 0),
                        pnl=float(row.get("RealizedMTM") or row.get("UnrealizedMTM") or 0),
                    )
                )
            if out:
                return out
        except Exception as exc:
            logger.warning("Live positions fetch failed: %s", exc)
        positions = list(self.positions.values())
        if portfolio_id:
            positions = [p for p in positions if p.portfolio_id == portfolio_id]
        return positions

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


# Singleton client used across the app
jainam_client = JainamXTSClient()
jainam_broker = JainamBroker(jainam_client)