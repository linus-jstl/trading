import asyncio
import logging
import signal
from typing import Any, Literal
from uuid import uuid4

from trading.alpaca_rest import AlpacaRest, AlpacaApiError
from trading.alpaca_stream import AlpacaStream, BarCallback
from trading.config import AppConfig
from trading.models import Order, Position, Quote
from trading.runner import Runner
from trading.store import TradingStore
from trading.trade_stream import AlpacaTradeStream
from trading.runner import ManagedStrategy
from trading.budget_controller import BudgetController

from trading.strategies import create_strategy

logger = logging.getLogger(__name__)


class TradingController:
    """Zentrale Steuerungsschicht zwischen Schnittstellen (CLI/API) und Broker-Logik."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.store = TradingStore(config.db_path)
        self.budget_controller = BudgetController(config, self.store)

    def rebalance_budgets(self) -> list[dict[str, Any]]:
        self._sync_wallets()
        return self.budget_controller.rebalance(reason="Manueller CLI-Ausgleich", force=True)

    async def fetch_account(self) -> dict[str, Any]:
        async with AlpacaRest(self.config) as rest:
            return await rest.get_account()

    async def fetch_clock(self) -> dict[str, Any]:
        async with AlpacaRest(self.config) as rest:
            return await rest.get_clock()

    async def fetch_positions(self) -> list[Position]:
        async with AlpacaRest(self.config) as rest:
            return await rest.get_positions()

    async def fetch_orders(self, status: str = "open") -> list[Order]:
        async with AlpacaRest(self.config) as rest:
            return await rest.get_orders(status=status)

    async def fetch_quote(self, symbol: str) -> Quote:
        async with AlpacaRest(self.config) as rest:
            return await rest.get_latest_quote(symbol)

    async def place_manual_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
    ) -> Order:
        client_order_id = f"manual-{symbol.upper()}-{uuid4().hex[:8]}"
        async with AlpacaRest(self.config) as rest:
            order = await rest.submit_market_order(
                symbol=symbol,
                side=side,
                qty=qty,
                client_order_id=client_order_id,
            )
            self.store.upsert_order(order)
            self.store.record_event(
                "MANUAL_ORDER",
                f"Manuelle Order: {order.side.upper()} {int(order.qty)} {order.symbol} (status={order.status})",
            )
            return order

    async def halt(self, reason: str = "Manueller Soft-Halt") -> int:
        """Versetzt den Bot in Soft-Halt und storniert alle offenen Orders."""
        async with AlpacaRest(self.config) as rest:
            canceled = await rest.cancel_all_orders()
        self.store.set_halted(True, reason=reason)
        msg = f"Soft-Halt aktiviert ({reason}). {len(canceled)} offene Order(s) storniert."
        logger.warning(msg)
        self.store.record_event("HALT", msg, level="WARNING")
        return len(canceled)

    def resume(self) -> None:
        """Hebt den Soft-Halt wieder auf."""
        self.store.set_halted(False)
        msg = "Soft-Halt aufgehoben. Trading ist wieder aktiv."
        logger.info(msg)
        self.store.record_event("RESUME", msg)

    async def get_status(self) -> dict[str, Any]:
        halted, halt_reason = self.store.is_halted()
        async with AlpacaRest(self.config) as rest:
            account_data, clock_data, positions_data = await asyncio.gather(
                rest.get_account(),
                rest.get_clock(),
                rest.get_positions(),
            )
        return {
            "halted": halted,
            "halt_reason": halt_reason,
            "market_open": bool(clock_data.get("is_open")),
            "equity": account_data.get("equity"),
            "buying_power": account_data.get("buying_power"),
            "open_positions": len(positions_data),
            "db_path": str(self.store.db_path),
            "recent_orders": self.store.get_recent_orders(limit=5),
        }

    def fetch_events(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.get_recent_events(limit=limit)

    async def stream_bars(self, on_bar: BarCallback | None = None) -> None:
        stream = AlpacaStream(self.config, on_bar=on_bar)
        await stream.run()

    def _sync_wallets(self) -> None:
        for strat_cfg in self.config.strategies:
            self.store.sync_strategy_wallet(
                strategy_id=strat_cfg.id,
                strategy_type=strat_cfg.type,
                allocated_budget=strat_cfg.budget,
                enabled=strat_cfg.enabled,
            )

    def fetch_strategy_wallets(self) -> list[dict[str, Any]]:
        self._sync_wallets()
        wallets = self.store.get_all_strategy_wallets()
        for w in wallets:
            w["positions"] = self.store.get_all_strategy_positions(strategy_id=w["strategy_id"])
        return wallets

    def update_strategy_budget(self, strategy_id: str, new_budget: float) -> dict[str, Any]:
        self._sync_wallets()
        updated = self.store.set_strategy_budget(strategy_id, new_budget)
        self.store.record_event(
            "BUDGET_UPDATED",
            f"Budget für '{strategy_id}' auf {new_budget:.2f} $ gesetzt (verfügbar: {updated['available_cash']:.2f} $).",
        )
        return updated

    def toggle_strategy(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        self._sync_wallets()
        updated = self.store.set_strategy_enabled(strategy_id, enabled)
        state_text = "aktiviert" if enabled else "deaktiviert"
        self.store.record_event(
            "STRATEGY_TOGGLED",
            f"Strategie '{strategy_id}' wurde per Steuerung {state_text}.",
        )
        return updated

    def fetch_signals(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.get_recent_signals(limit=limit)

    def fetch_bars_stats(self) -> list[dict[str, Any]]:
        return self.store.get_bars_stats()

    def fetch_recent_bars(self, symbol: str, limit: int = 100) -> list[dict[str, Any]]:
        bars = self.store.get_recent_bars(symbol=symbol, limit=limit)
        return [b.to_dict() for b in bars]

    async def backfill_bars(
        self,
        symbols: list[str] | None = None,
        lookback_days: int | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Lädt historische Minutenkerzen über Alpaca Data REST und speichert sie in SQLite."""
        target_symbols = [s.strip().upper() for s in (symbols or self.config.all_symbols)]
        days = lookback_days if lookback_days is not None else self.config.warmup.lookback_days
        results: list[dict[str, Any]] = []

        async with AlpacaRest(self.config) as rest:
            for sym in target_symbols:
                fetched = await rest.get_historical_bars(
                    symbol=sym,
                    limit=limit,
                    lookback_days=days,
                )
                saved_count = self.store.save_bars(fetched, source="historical")
                results.append(
                    {
                        "symbol": sym,
                        "fetched": len(fetched),
                        "saved": saved_count,
                        "first_timestamp": fetched[0].timestamp.isoformat() if fetched else None,
                        "last_timestamp": fetched[-1].timestamp.isoformat() if fetched else None,
                    }
                )

        self.store.record_event(
            "BARS_BACKFILL",
            f"Historische Kerzen nachgeladen: {[(r['symbol'], r['saved']) for r in results]}",
        )
        return results

    async def warmup_strategies(
        self,
        rest: Any,
        managed_strategies: list[ManagedStrategy],
    ) -> dict[str, int]:
        """Lädt beim Serverstart historische Kerzen und wärmt alle aktiven Strategien vor."""
        if not self.config.warmup.enabled or not managed_strategies:
            return {}

        needed_per_symbol: dict[str, int] = {}
        for managed in managed_strategies:
            strat_symbols = managed.config.symbols or self.config.symbols
            req_bars = max(self.config.warmup.min_bars, managed.instance.warmup_bars_needed)
            for sym in strat_symbols:
                clean = sym.upper()
                needed_per_symbol[clean] = max(needed_per_symbol.get(clean, 0), req_bars)

        warmed_counts: dict[str, int] = {}
        for sym, needed in sorted(needed_per_symbol.items()):
            try:
                fetched = await rest.get_historical_bars(
                    symbol=sym,
                    limit=needed,
                    lookback_days=self.config.warmup.lookback_days,
                )
                self.store.save_bars(fetched, source="historical")
            except AlpacaApiError as exc:
                logger.warning(
                    "Historischer Abruf für %s fehlgeschlagen (%s) – nutze lokalen SQLite-Cache.",
                    sym,
                    exc,
                )

            history = self.store.get_recent_bars(symbol=sym, limit=needed)
            warmed_counts[sym] = len(history)
            if not history:
                continue

            for managed in managed_strategies:
                strat_symbols = [s.upper() for s in (managed.config.symbols or self.config.symbols)]
                if sym in strat_symbols:
                    managed.instance.warm_up(history)

        summary = ", ".join(f"{sym}={cnt}" for sym, cnt in warmed_counts.items())
        logger.info("Strategie-Warm-up abgeschlossen (%s Kerzen).", summary or "keine")
        self.store.record_event("WARMUP_COMPLETE", f"Strategie-Warm-up abgeschlossen ({summary}).")
        return warmed_counts

    async def run_bot(self) -> None:
        self._sync_wallets()
        managed_strategies: list[ManagedStrategy] = []
        for strat_cfg in self.config.strategies:
            if not strat_cfg.enabled:
                continue
            instance = create_strategy(
                strategy_type=strat_cfg.type,
                instance_id=strat_cfg.id,
                params=strat_cfg.params,
            )
            managed_strategies.append(ManagedStrategy(config=strat_cfg, instance=instance))

        active_names = [f"{m.config.id}({m.config.type}, {m.config.budget:.0f}$)" for m in managed_strategies]
        self.store.record_event(
            "BOT_START",
            f"Trading-Runner gestartet (Strategien={active_names}, Symbole={self.config.all_symbols})",
        )

        async with AlpacaRest(self.config) as rest:
            await self.warmup_strategies(rest, managed_strategies)
            runner = Runner(self.config, rest, managed_strategies, self.store, budget_controller=self.budget_controller)
            market_stream = AlpacaStream(self.config, on_bar=runner.handle_bar)
            trade_stream = AlpacaTradeStream(self.config, store=self.store)

            tasks: list[asyncio.Future[Any] | asyncio.Task[Any]] = [
                asyncio.create_task(market_stream.run()),
                asyncio.create_task(trade_stream.run()),
            ]

            api_server: Any = None
            if self.config.api.enabled:
                import uvicorn
                from trading.api import create_app

                uvi_config = uvicorn.Config(
                    create_app(self),
                    host=self.config.api.host,
                    port=self.config.api.port,
                    log_level=self.config.log_level.lower(),
                )
                api_server = uvicorn.Server(uvi_config)
                api_server.install_signal_handlers = lambda: None  
                tasks.append(asyncio.create_task(api_server.serve()))
            loop = asyncio.get_running_loop()
            
            def _request_shutdown() -> None:
                logger.info("Shutdown-Signal empfangen – beende Streams sauber...")
                market_stream.stop()
                trade_stream.stop()

            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, _request_shutdown)
                except NotImplementedError:
                    pass

            try:
                await asyncio.gather(
                    market_stream.run(),
                    trade_stream.run(),
                )
            finally:
                self.store.record_event("BOT_STOP", "Trading-Runner sauber beendet.")