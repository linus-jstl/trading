from dataclasses import dataclass
import logging
from typing import Any, Literal, Protocol
from uuid import uuid4

from trading.alpaca_rest import AlpacaApiError
from trading.config import AppConfig, StrategyInstanceConfig
from trading.models import Bar, Order, Position
from trading.store import TradingStore
from trading.strategy import Strategy
from trading.budget_controller import BudgetController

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


@dataclass
class ManagedStrategy:
    config: StrategyInstanceConfig
    instance: Strategy


class Runner:
    """Verarbeitet Minutenkerzen über mehrere Strategien mit eigenen Dollar-Budgets."""

    def __init__(
        self,
        config: AppConfig,
        rest: BrokerClient,
        strategies: list[ManagedStrategy],
        store: TradingStore,
        budget_controller: BudgetController | None = None,
    ) -> None:
        self._config = config
        self._rest = rest
        self._strategies = strategies
        self._store = store
        self._budget_controller = budget_controller

    async def handle_bar(self, bar: Bar) -> list[Order]:
        self._store.save_bar(bar, source="live")
        
        halted, halt_reason = self._store.is_halted()
        if halted:
            logger.info(
                "Soft-Halt aktiv (%s) – Bar für %s wird nicht gehandelt.",
                halt_reason or "kein Grund angegeben",
                bar.symbol,
            )
            return []

        matching = [m for m in self._strategies if m.config.enabled and bar.symbol in m.config.symbols]
        if not matching:
            return []

        clock = await self._rest.get_clock()
        if not clock.get("is_open", False):
            logger.debug("Markt geschlossen – Bar für %s wird ignoriert.", bar.symbol)
            return []

        broker_position = await self._rest.get_position(bar.symbol)
        broker_qty = broker_position.qty if broker_position is not None else 0.0
        open_orders = await self._rest.get_orders(status="open")

        placed_orders: list[Order] = []

        for managed in matching:
            order = await self._evaluate_strategy(
                managed=managed,
                bar=bar,
                broker_qty=broker_qty,
                open_orders=open_orders,
            )
            if order is not None:
                placed_orders.append(order)
                open_orders.append(order)
                if order.side.lower() == "sell":
                    broker_qty = max(0.0, broker_qty - order.qty)

        return placed_orders

    async def _evaluate_strategy(
        self,
        managed: ManagedStrategy,
        bar: Bar,
        broker_qty: float,
        open_orders: list[Order],
    ) -> Order | None:
        strat_cfg = managed.config
        strategy = managed.instance
        strategy_id = strat_cfg.id
        wallet = self._store.get_strategy_wallet(strategy_id)
        if wallet is not None and not bool(wallet["enabled"]):
            logger.debug("[%s] Strategie ist deaktiviert – Bar wird übersprungen.", strategy_id)
            return None
        
        strat_pos = self._store.get_strategy_position(strategy_id, bar.symbol)
        strat_qty = float(strat_pos["qty"])

        signal = strategy.on_bar(bar, strat_qty)
        if signal.side == "HOLD":
            logger.debug("[%s] %s -> HOLD (%s)", strategy_id, bar.symbol, signal.reason)
            return None

        logger.info("[%s] %s -> %s (%s)", strategy_id, bar.symbol, signal.side, signal.reason)

        if any(
            o.symbol == bar.symbol and o.client_order_id.startswith(f"{strategy_id}__")
            for o in open_orders
        ):
            msg = f"[{strategy_id}] Order für {bar.symbol} blockiert: Bereits eine offene Order vorhanden."
            logger.warning(msg)
            self._store.record_signal(signal, strategy_id, executed=False)
            self._store.record_event("ORDER_BLOCKED", msg, level="WARNING")
            return None

        order_side: Literal["buy", "sell"]
        qty: int
        reserved_cash = 0.0

        if signal.side == "BUY":
            if self._budget_controller is not None and self._budget_controller.enabled:
                self._budget_controller.ausgleichen(
                    market_prices={bar.symbol: bar.close},
                    reason=f"Neueroeffnung {bar.symbol} durch '{strategy_id}'",
                )
            if strat_qty + strat_cfg.order_qty > strat_cfg.max_position_qty:
                msg = (
                    f"[{strategy_id}] BUY blockiert: Stückzahl {strat_qty:.0f} + {strat_cfg.order_qty} "
                    f"überschreitet Strategie-Maximum {strat_cfg.max_position_qty}."
                )
                logger.warning(msg)
                self._store.record_signal(signal, strategy_id, executed=False)
                self._store.record_event("RISK_BLOCKED", msg, level="WARNING")
                return None

            wallet = self._store.get_strategy_wallet(strategy_id)
            available_cash = float(wallet["available_cash"]) if wallet else 0.0
            estimated_cost = strat_cfg.order_qty * bar.close

            if estimated_cost > available_cash:
                msg = (
                    f"[{strategy_id}] BUY blockiert: Geschätzte Kosten {estimated_cost:.2f} $ "
                    f"übersteigen verfügbares Budget ({available_cash:.2f} $)."
                )
                logger.warning(msg)
                self._store.record_signal(signal, strategy_id, executed=False)
                self._store.record_event("BUDGET_BLOCKED", msg, level="WARNING")
                return None

            order_side = "buy"
            qty = strat_cfg.order_qty
            reserved_cash = estimated_cost
            self._store.reserve_cash_for_order(strategy_id, reserved_cash)

        else:  
            if strat_qty <= 0 or broker_qty <= 0:
                msg = (
                    f"[{strategy_id}] SELL blockiert: Keine eigene Position vorhanden "
                    f"(strategie_qty={strat_qty:.2f}, broker_qty={broker_qty:.2f})."
                )
                logger.warning(msg)
                self._store.record_signal(signal, strategy_id, executed=False)
                self._store.record_event("RISK_BLOCKED", msg, level="WARNING")
                return None

            qty = min(strat_cfg.order_qty, int(strat_qty), int(broker_qty))
            if qty <= 0:
                self._store.record_signal(signal, strategy_id, executed=False)
                return None
            order_side = "sell"

        client_order_id = f"{strategy_id}__{bar.symbol}__{int(bar.timestamp.timestamp())}__{uuid4().hex[:6]}"[:48]

        try:
            order = await self._rest.submit_market_order(
                symbol=bar.symbol,
                side=order_side,
                qty=qty,
                client_order_id=client_order_id,
            )
            self._store.record_signal(signal, strategy_id, executed=True)
            self._store.upsert_order(order, strategy_id=strategy_id, reserved_amount=reserved_cash)
            summary = (
                f"[{strategy_id}] Order gesendet: {order.side.upper()} {int(order.qty)} {order.symbol} "
                f"(status={order.status})"
            )
            logger.info("%s [id=%s]", summary, order.id)
            self._store.record_event("ORDER_SUBMITTED", summary)
            return order
        except AlpacaApiError as exc:
            if reserved_cash > 0:
                self._store.release_reserved_cash(strategy_id, reserved_cash)
            self._store.record_signal(signal, strategy_id, executed=False)
            err_msg = f"[{strategy_id}] Order für {bar.symbol} von Alpaca abgelehnt: {exc}"
            logger.error(err_msg)
            self._store.record_event("ORDER_ERROR", err_msg, level="ERROR")
            return None