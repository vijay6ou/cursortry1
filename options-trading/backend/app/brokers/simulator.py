"""Simulator broker — paper trading order execution."""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Optional
from uuid import uuid4

from app.core.enums import OrderStatus, OrderType, TransactionType
from app.market.feed import market_data
from app.models.schemas import Order, Position


class SimulatorBroker:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.orders: dict[str, Order] = {}
        self.positions: dict[str, Position] = {}  # key: portfolio_id:leg_id:symbol
        self.slippage_bps: float = 2.0  # 0.02%
        self._load_persisted()

    def _load_persisted(self) -> None:
        """Restore the paper book so a process restart cannot erase trades."""
        try:
            from app.storage.dashboard_store import load_state

            raw = load_state("simulator_broker", {}) or {}
            self.orders = {
                item["id"]: Order.model_validate(item)
                for item in (raw.get("orders") or [])
                if item.get("id")
            }
            restored_positions: dict[str, Position] = {}
            for item in raw.get("positions") or []:
                pos = Position.model_validate(item)
                key = (
                    item.get("_store_key")
                    or f"{pos.portfolio_id}:{pos.leg_id}:{pos.trading_symbol}"
                )
                restored_positions[key] = pos
            self.positions = restored_positions
            self.slippage_bps = float(raw.get("slippage_bps", self.slippage_bps))
        except Exception:
            # A damaged optional paper book must not prevent the trading API booting.
            self.orders = {}
            self.positions = {}

    def _persist(self) -> None:
        try:
            from app.storage.dashboard_store import save_state

            save_state(
                "simulator_broker",
                {
                    "version": 1,
                    "slippage_bps": self.slippage_bps,
                    "orders": [
                        order.model_dump(mode="json") for order in self.orders.values()
                    ],
                    "positions": [
                        {
                            **position.model_dump(mode="json"),
                            "_store_key": key,
                        }
                        for key, position in self.positions.items()
                    ],
                },
            )
        except Exception:
            # Order handling must remain available if persistence is temporarily down.
            pass

    def place_order(self, order: Order, wait_fill: bool = True) -> Order:
        """wait_fill accepted for API parity with LIVE broker (SIM fills immediately)."""
        _ = wait_fill
        with self._lock:
            from app.market.qty_rules import infer_underlying, normalize_order_qty

            lot, freeze, slices = normalize_order_qty(
                order.qty,
                symbol=infer_underlying(order.trading_symbol),
                trading_symbol=order.trading_symbol,
            )
            if not slices:
                order.status = OrderStatus.REJECTED
                order.message = (
                    f"Qty {order.qty} not a multiple of lot size {lot} (freeze={freeze})"
                )
                self.orders[order.id] = order
                self._persist()
                return order

            # Simulator fills all slices in one shot (still validates lot/freeze rules)
            order.qty = sum(slices)
            order.id = order.id or uuid4().hex[:12]
            order.placed_at = datetime.utcnow()
            order.updated_at = order.placed_at

            quote = market_data.quote(order.trading_symbol)
            if not quote:
                order.status = OrderStatus.REJECTED
                order.message = "No market quote"
                self.orders[order.id] = order
                self._persist()
                return order

            fill_price = self._fill_price(order, quote.ltp, quote.bid, quote.ask)
            if order.order_type == OrderType.LIMIT and order.price is not None:
                if order.transaction == TransactionType.BUY and fill_price > order.price:
                    # leave open if limit not marketable; for sim fill at limit if close
                    if quote.ask <= order.price * 1.01:
                        fill_price = min(order.price, quote.ask)
                    else:
                        order.status = OrderStatus.OPEN
                        order.message = "Limit pending"
                        self.orders[order.id] = order
                        self._persist()
                        return order
                if order.transaction == TransactionType.SELL and fill_price < order.price:
                    if quote.bid >= order.price * 0.99:
                        fill_price = max(order.price, quote.bid)
                    else:
                        order.status = OrderStatus.OPEN
                        order.message = "Limit pending"
                        self.orders[order.id] = order
                        self._persist()
                        return order

            order.avg_price = round(fill_price, 2)
            order.filled_qty = order.qty
            order.status = OrderStatus.COMPLETE
            if len(slices) > 1:
                order.message = f"Filled (simulator, sliced {slices})"
            else:
                order.message = "Filled (simulator)"
            self.orders[order.id] = order
            self._update_position(order)
            self._persist()
            return order

    def _fill_price(self, order: Order, ltp: float, bid: float, ask: float) -> float:
        slip = self.slippage_bps / 10000.0
        if order.transaction == TransactionType.BUY:
            base = ask if ask > 0 else ltp
            return base * (1 + slip)
        base = bid if bid > 0 else ltp
        return base * (1 - slip)

    def _pos_key(self, order: Order) -> str:
        return f"{order.portfolio_id}:{order.leg_id}:{order.trading_symbol}"

    def _update_position(self, order: Order) -> None:
        key = self._pos_key(order)
        pos = self.positions.get(key)
        signed = order.qty if order.transaction == TransactionType.BUY else -order.qty

        if order.is_exit:
            if not pos:
                return
            # reduce position
            if pos.transaction == TransactionType.BUY:
                pos.qty = max(0, pos.qty - order.filled_qty)
            else:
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
                qty=order.filled_qty,
                avg_price=order.avg_price or 0.0,
                ltp=order.avg_price or 0.0,
                strategy_tag=order.strategy_tag,
            )
            return

        # average up
        total_qty = pos.qty + order.filled_qty
        pos.avg_price = ((pos.avg_price * pos.qty) + (order.avg_price or 0) * order.filled_qty) / max(
            total_qty, 1
        )
        pos.qty = total_qty
        self.positions[key] = pos

    def cancel_order(self, order_id: str) -> Optional[Order]:
        with self._lock:
            order = self.orders.get(order_id)
            if not order:
                return None
            if order.status in (OrderStatus.OPEN, OrderStatus.PENDING, OrderStatus.PARTIAL):
                order.status = OrderStatus.CANCELLED
                order.updated_at = datetime.utcnow()
                order.message = "Cancelled"
                self._persist()
            return order

    def get_order(self, order_id: str) -> Optional[Order]:
        with self._lock:
            order = self.orders.get(order_id)
            if order is None:
                for o in self.orders.values():
                    if getattr(o, "client_order_id", None) == order_id or getattr(
                        o, "app_order_id", None
                    ) == order_id:
                        return o
            return order

    def modify_to_market(self, order_id: str) -> Optional[Order]:
        with self._lock:
            order = self.orders.get(order_id)
            if not order or order.status not in (
                OrderStatus.OPEN,
                OrderStatus.PENDING,
                OrderStatus.PARTIAL,
            ):
                return order
            remaining = order.qty - order.filled_qty
            if remaining <= 0:
                return order
            order.order_type = OrderType.MARKET
            order.qty = remaining
            return self.place_order(order)

    def list_orders(self, portfolio_id: str | None = None) -> list[Order]:
        with self._lock:
            orders = list(self.orders.values())
            if portfolio_id:
                orders = [o for o in orders if o.portfolio_id == portfolio_id]
            return sorted(orders, key=lambda o: o.placed_at, reverse=True)

    def list_positions(self, portfolio_id: str | None = None) -> list[Position]:
        with self._lock:
            positions = list(self.positions.values())
            if portfolio_id:
                positions = [p for p in positions if p.portfolio_id == portfolio_id]
            # refresh LTP / PnL
            for p in positions:
                q = market_data.quote(p.trading_symbol)
                if q:
                    p.ltp = q.ltp
                    if p.transaction == TransactionType.BUY:
                        p.pnl = (p.ltp - p.avg_price) * p.qty
                    else:
                        p.pnl = (p.avg_price - p.ltp) * p.qty
            return positions

    def has_open_position(self, portfolio_id: str, leg_id: int, trading_symbol: str) -> bool:
        key = f"{portfolio_id}:{leg_id}:{trading_symbol}"
        with self._lock:
            return key in self.positions and self.positions[key].qty > 0

    def _resolve_part_qty(self, open_qty: int, value: str, action: str, lot_size: int = 1) -> int:
        from app.market.qty_rules import align_qty

        lot = max(1, int(lot_size or 1))
        raw = (value or "").strip()
        if raw.endswith("%"):
            pct = float(raw[:-1] or 0)
            qty = int(round(open_qty * pct / 100.0))
        else:
            qty = int(float(raw or 0))
        qty = align_qty(qty, lot)
        if action == "exit":
            open_aligned = align_qty(open_qty, lot) or open_qty
            return max(0, min(open_aligned, qty))
        return max(0, qty)

    def adjust_position(
        self,
        *,
        trading_symbol: str,
        action: str,
        value: str = "100%",
        portfolio_id: str | None = None,
    ) -> dict:
        """part_exit / part_entry / squareoff against simulator positions (incl. CHAIN)."""
        from app.core.enums import OptionType, Product
        from app.core.enums import Exchange as Ex
        from app.market.qty_rules import align_qty, infer_underlying, resolve_lot_and_freeze

        positions = self.list_positions(portfolio_id)
        pos = next((p for p in positions if p.trading_symbol == trading_symbol), None)
        if not pos and not portfolio_id:
            pos = next(
                (p for p in self.list_positions() if p.trading_symbol == trading_symbol),
                None,
            )
        if not pos:
            raise ValueError(f"No open position for {trading_symbol}")

        lot, _freeze = resolve_lot_and_freeze(
            infer_underlying(trading_symbol),
            trading_symbol=trading_symbol,
        )
        open_qty = align_qty(abs(int(pos.qty)), lot) or abs(int(pos.qty))
        if action == "squareoff":
            qty = open_qty
            side = (
                TransactionType.SELL
                if pos.transaction == TransactionType.BUY
                else TransactionType.BUY
            )
        elif action == "part_exit":
            qty = self._resolve_part_qty(open_qty, value, "exit", lot)
            side = (
                TransactionType.SELL
                if pos.transaction == TransactionType.BUY
                else TransactionType.BUY
            )
        elif action == "part_entry":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = pos.transaction
        elif action == "buy":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = TransactionType.BUY
        elif action == "sell":
            qty = self._resolve_part_qty(open_qty, value, "entry", lot)
            side = TransactionType.SELL
        else:
            raise ValueError(f"Unknown action {action}")
        if qty <= 0:
            raise ValueError(
                f"Quantity resolved to 0 (lot={lot}; value={value!r}; open={open_qty})"
            )

        order = Order(
            portfolio_id=pos.portfolio_id or "CHAIN",
            portfolio_name=pos.portfolio_name or trading_symbol,
            leg_id=pos.leg_id or 0,
            exchange=pos.exchange if isinstance(pos.exchange, Ex) else Ex.NSEFO,
            trading_symbol=trading_symbol,
            transaction=side,
            option_type=pos.option_type or OptionType.CE,
            product=pos.product or Product.NRML,
            order_type=OrderType.MARKET,
            qty=qty,
            is_exit=action in ("part_exit", "squareoff")
            or (
                (action == "sell" and pos.transaction == TransactionType.BUY)
                or (action == "buy" and pos.transaction == TransactionType.SELL)
            ),
            strategy_tag=pos.strategy_tag or "CHAIN",
        )
        placed = self.place_order(order)
        return {
            "ok": placed.status != OrderStatus.REJECTED,
            "order": placed.model_dump(mode="json"),
            "action": action,
            "qty": placed.filled_qty or qty,
            "side": side.value,
            "lot_size": lot,
        }


broker = SimulatorBroker()