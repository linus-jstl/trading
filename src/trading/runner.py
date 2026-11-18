import logging
from typing import Any, Literal, Protocol
from uuid import uuid4

from trading.alpaca_rest import AlpacaApiError
from trading.config import AppConfig
from trading.models import Bar, Order, Position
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
    """Verarbeitet eingehende Minutenkerzen, prüft Risikoregeln und sendet Orders."""

    def __init__(self, config: AppConfig, rest: BrokerClient, strategy: Strategy) -> None:
        self._config = config
        self._rest = rest
        self._strategy = strategy

    async def handle_bar(self, bar: Bar) -> Order | None:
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
            logger.warning(
                "Order für %s blockiert: Es existiert bereits eine offene Order.",
                bar.symbol,
            )
            return None

        order_side: Literal["buy", "sell"]
        qty: int

        if signal.side == "BUY":
            if current_qty + self._config.order_qty > self._config.max_position_qty:
                logger.warning(
                    "BUY-Order für %s blockiert: Aktuell %.0f + %d überschreitet Maximum %d.",
                    bar.symbol,
                    current_qty,
                    self._config.order_qty,
                    self._config.max_position_qty,
                )
                return None
            order_side = "buy"
            qty = self._config.order_qty
        else:  # SELL
            if current_qty <= 0:
                logger.warning("SELL-Order für %s blockiert: Keine offene Position (Short-Schutz).", bar.symbol)
                return None
            qty = min(self._config.order_qty, int(current_qty))
            if qty <= 0:
                logger.warning("SELL-Order für %s blockiert: Verkaufsmenge <= 0 (qty=%.4f).", bar.symbol, current_qty)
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
            logger.info(
                "Order gesendet: %s %d %s (id=%s, status=%s)",
                order.side.upper(),
                int(order.qty),
                order.symbol,
                order.id,
                order.status,
            )
            return order
        except AlpacaApiError as exc:
            logger.error("Order für %s von Alpaca abgelehnt: %s", bar.symbol, exc)
            return None