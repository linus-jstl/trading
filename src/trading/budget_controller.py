import logging
from typing import Any

from trading.config import AppConfig
from trading.store import TradingStore

logger = logging.getLogger(__name__)


class BudgetController:
    """Passt die Budgets aktiver Strategien prozentual am Gesamtwert an."""

    def __init__(self, config: AppConfig, store: TradingStore) -> None:
        self._config = config
        self._store = store
        self.enabled: bool = config.budget_controller.enabled

        if self.enabled:
            self._store.on_position_closed = self._on_position_closed

    def _on_position_closed(self, strategy_id: str, symbol: str) -> None:
        if not self.enabled:
            return
        logger.info(
            "Position %s in Strategie '%s' geschlossen – starte Budget-Ausgleich...",
            symbol,
            strategy_id,
        )
        self.rebalance(reason=f"Position {symbol} in '{strategy_id}' geschlossen")

    def rebalance(
        self,
        market_prices: dict[str, float] | None = None,
        reason: str = "Manueller Ausgleich",
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Verteilt den Gesamtwert aller aktiven Strategien nach ihren Ziel-Prozentsätzen."""
        if not self.enabled and not force:
            return []

        prices = {k.upper(): v for k, v in (market_prices or {}).items()}
        cfg_by_id = {s.id: s for s in self._config.strategies if s.enabled}
        wallets = [w for w in self._store.get_all_strategy_wallets() if w["enabled"] and w["strategy_id"] in cfg_by_id]

        if not wallets:
            return []

        weights: dict[str, float] = {}
        for w in wallets:
            sid = w["strategy_id"]
            cfg_pct = cfg_by_id[sid].target_pct
            db_pct = w.get("target_pct")
            weights[sid] = float(cfg_pct if cfg_pct is not None else (db_pct or w["allocated_budget"]))

        weight_sum = sum(weights.values())
        if weight_sum <= 0:
            return []
        for sid in weights:
            weights[sid] /= weight_sum

        snapshots: list[dict[str, Any]] = []
        total_equity = 0.0
        total_free_cash = 0.0

        for w in wallets:
            sid = w["strategy_id"]
            free_cash = float(w["available_cash"])
            reserved_cash = float(w["reserved_cash"])
            positions = self._store.get_all_strategy_positions(strategy_id=sid)

            invested_value = 0.0
            for pos in positions:
                sym = str(pos["symbol"]).upper()
                unit_price = prices.get(sym, float(pos["avg_entry_price"]))
                invested_value += float(pos["qty"]) * unit_price

            locked_capital = reserved_cash + invested_value
            equity = free_cash + locked_capital

            total_equity += equity
            total_free_cash += free_cash
            snapshots.append(
                {
                    "strategy_id": sid,
                    "old_budget": float(w["allocated_budget"]),
                    "old_available": free_cash,
                    "locked_capital": locked_capital,
                    "equity": equity,
                    "target_pct": round(weights[sid] * 100.0, 2),
                }
            )

        desired_free_sum = 0.0
        for snap in snapshots:
            sid = snap["strategy_id"]
            new_budget = round(total_equity * weights[sid], 2)
            desired_free = max(0.0, round(new_budget - snap["locked_capital"], 2))
            snap["allocated_budget"] = new_budget
            snap["desired_free"] = desired_free
            desired_free_sum += desired_free

        scale = 1.0
        if desired_free_sum > total_free_cash and desired_free_sum > 0:
            scale = total_free_cash / desired_free_sum

        allocations: list[dict[str, Any]] = []
        changes_summary: list[str] = []

        for snap in snapshots:
            new_available = round(snap["desired_free"] * scale, 2)
            allocations.append(
                {
                    "strategy_id": snap["strategy_id"],
                    "allocated_budget": snap["allocated_budget"],
                    "available_cash": new_available,
                    "target_pct": snap["target_pct"],
                }
            )
            if (
                abs(snap["allocated_budget"] - snap["old_budget"]) >= 0.01
                or abs(new_available - snap["old_available"]) >= 0.01
            ):
                changes_summary.append(
                    f"{snap['strategy_id']} ({snap['target_pct']:.0f}%): "
                    f"Budget {snap['old_budget']:.2f}$ -> {snap['allocated_budget']:.2f}$ "
                    f"(frei: {new_available:.2f}$)"
                )

        self._store.apply_rebalanced_budgets(allocations)

        if changes_summary:
            msg = f"Budget-Ausgleich ({reason}) | Gesamt={total_equity:.2f}$: " + ", ".join(changes_summary)
            logger.info(msg)
            self._store.record_event("BUDGET_REBALANCED", msg)

        return allocations