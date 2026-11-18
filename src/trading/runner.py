import logging
from typing import Any, Literal, Protocol
from uuid import uuid4

from trading.alpaca_rest import AlpacaApiError
from trading.config import AppConfig
from trading.models import Bar, Order, Position
from trading.store import TradingStore
from trading.strategy import Strategy

logger = logging.getLogger(__name__)


class BrokerClient(Protocol):
    """Schnittstelle für REST-Client und Test-Fakes."""

    async def get_clock(self) -> dict[str, Any]: ...
    async def get_position(self, symbol: str) -> Position | None: ...
    async def get_orders(self, status: str = "open", limit: int = 50) -> list[Order]: ...
    async def submit_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
    ) -> Order: ...


class Runner:
    """Verarbeitet eingehende Minutenkerzen, prüft Soft-Halt & Risikoregeln und sendet Orders."""

    def __init__(
        self,
        config: AppConfig,
        rest: BrokerClient,
        strategy: Strategy,
        store: TradingStore,
    ) -> None:
        self._config = config
        self._rest = rest
        self._strategy = strategy
        self._store = store

    async def handle_bar(self, bar: Bar) -> Order | None:
        halted, halt_reason = self._store.is_halted()
        if halted:
            logger.info(
                "Soft-Halt aktiv (%s) – Bar für %s wird nicht gehandelt.",
                halt_reason or "kein Grund angegeben",
                bar.symbol,
            )
            return None

        clock = await self._rest.get_clock()
        if not clock.get("is_open", False):
            logger.debug("Markt geschlossen – Bar für %s wird ignoriert.", bar.symbol)
            return None

        position = await self._rest.get_position(bar.symbol)
        current_qty = position.qty if position is not None else 0.0
        open_orders = await self._rest.get_orders(status="open")

        signal = self._strategy.on_bar(bar, current_qty)
        if signal.side == "HOLD":
            logger.debug("[%s] %s -> HOLD (%s)", self._strategy.name, bar.symbol, signal.reason)
            return None

        logger.info("[%s] %s -> %s (%s)", self._strategy.name, bar.symbol, signal.side, signal.reason)

        if any(o.symbol == bar.symbol for o in open_orders):
            msg = f"Order für {bar.symbol} blockiert: Es existiert bereits eine offene Order."
            logger.warning(msg)
            self._store.record_signal(signal, self._strategy.name, executed=False)
            self._store.record_event("ORDER_BLOCKED", msg, level="WARNING")
            return None

        order_side: Literal["buy", "sell"]
        qty: int

        if signal.side == "BUY":
            if current_qty + self._config.order_qty > self._config.max_position_qty:
                msg = (
                    f"BUY-Order für {bar.symbol} blockiert: Aktuell {current_qty:.0f} + "
                    f"{self._config.order_qty} überschreitet Maximum {self._config.max_position_qty}."
                )
                logger.warning(msg)
                self._store.record_signal(signal, self._strategy.name, executed=False)
                self._store.record_event("RISK_BLOCKED", msg, level="WARNING")
                return None
            order_side = "buy"
            qty = self._config.order_qty
        else: 
            if current_qty <= 0:
                msg = f"SELL-Order für {bar.symbol} blockiert: Keine offene Position (Short-Schutz)."
                logger.warning(msg)
                self._store.record_signal(signal, self._strategy.name, executed=False)
                self._store.record_event("RISK_BLOCKED", msg, level="WARNING")
                return None
            qty = min(self._config.order_qty, int(current_qty))
            if qty <= 0:
                msg = f"SELL-Order für {bar.symbol} blockiert: Verkaufsmenge <= 0 (qty={current_qty:.4f})."
                logger.warning(msg)
                self._store.record_signal(signal, self._strategy.name, executed=False)
                return None
            order_side = "sell"

        client_order_id = f"{self._strategy.name}-{bar.symbol}-{int(bar.timestamp.timestamp())}-{uuid4().hex[:6]}"
        try:
            order = await self._rest.submit_market_order(
                symbol=bar.symbol,
                side=order_side,
                qty=qty,
                client_order_id=client_order_id,
            )
            self._store.record_signal(signal, self._strategy.name, executed=True)
            self._store.upsert_order(order)
            summary = f"Order gesendet: {order.side.upper()} {int(order.qty)} {order.symbol} (status={order.status})"
            logger.info("%s [id=%s]", summary, order.id)
            self._store.record_event("ORDER_SUBMITTED", summary)
            return order
        except AlpacaApiError as exc:
            self._store.record_signal(signal, self._strategy.name, executed=False)
            err_msg = f"Order für {bar.symbol} von Alpaca abgelehnt: {exc}"
            logger.error(err_msg)
            self._store.record_event("ORDER_ERROR", err_msg, level="ERROR")
            return None