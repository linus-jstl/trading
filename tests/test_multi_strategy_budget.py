from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr
import pytest

from trading.config import AppConfig, SecretsConfig, StrategyInstanceConfig
from trading.models import Bar, Order, Position, Signal
from trading.runner import ManagedStrategy, Runner
from trading.store import TradingStore
from trading.strategy import Strategy


class ScriptedStrategy(Strategy):
    def __init__(self, name: str, next_side: Literal["BUY", "SELL", "HOLD"]) -> None:
        self.name = name
        self.next_side = next_side

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        return Signal(symbol=bar.symbol, side=self.next_side, reason="Test", timestamp=bar.timestamp)


class FakeBroker:
    def __init__(self) -> None:
        self.orders: list[Order] = []
        self.broker_qty: float = 0.0

    async def get_clock(self) -> dict[str, Any]:
        return {"is_open": True}

    async def get_position(self, symbol: str) -> Position | None:
        if self.broker_qty <= 0:
            return None
        return Position(symbol=symbol, qty=self.broker_qty, avg_entry_price=500.0, market_value=500.0, unrealized_pl=0.0)

    async def get_orders(self, status: str = "open", limit: int = 50) -> list[Order]:
        return [o for o in self.orders if o.status in ("new", "accepted")]

    async def submit_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
    ) -> Order:
        order = Order(
            id=f"ord-{len(self.orders) + 1}",
            client_order_id=client_order_id,
            symbol=symbol,
            side=side,
            qty=float(qty),
            type="market",
            status="accepted",
            submitted_at=datetime(2026, 11, 18, 17, 0, 0, tzinfo=timezone.utc),
        )
        self.orders.append(order)
        return order


@pytest.mark.asyncio
async def test_strategies_have_isolated_budgets_and_positions(tmp_path: Path) -> None:
    strat_a_cfg = StrategyInstanceConfig(
        id="strat_a",
        type="sma_cross",
        budget=600.0,
        symbols=["SPY"],
        order_qty=1,
        max_position_qty=5,
    )
    strat_b_cfg = StrategyInstanceConfig(
        id="strat_b",
        type="sma_cross",
        budget=400.0,
        symbols=["SPY"],
        order_qty=1,
        max_position_qty=5,
    )
    cfg = AppConfig(
        symbols=["SPY"],
        db_path=str(tmp_path / "multi.db"),
        strategies=[strat_a_cfg, strat_b_cfg],
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )

    store = TradingStore(cfg.db_path)
    store.sync_strategy_wallet("strat_a", "sma_cross", 600.0)
    store.sync_strategy_wallet("strat_b", "sma_cross", 400.0)

    strat_a = ScriptedStrategy("strat_a", "BUY")
    strat_b = ScriptedStrategy("strat_b", "BUY")
    broker = FakeBroker()

    runner = Runner(
        cfg,
        broker,
        [
            ManagedStrategy(strat_a_cfg, strat_a),
            ManagedStrategy(strat_b_cfg, strat_b),
        ],
        store,
    )

    bar = Bar(
        symbol="SPY",
        timestamp=datetime(2026, 11, 18, 17, 1, 0, tzinfo=timezone.utc),
        open=500.0,
        high=500.0,
        low=500.0,
        close=500.0,
        volume=100,
    )

    # strat_a hat 600 $ -> kauft 1 SPY (500 $); strat_b hat nur 400 $ -> wird blockiert!
    sent = await runner.handle_bar(bar)
    assert len(sent) == 1
    assert sent[0].client_order_id.startswith("strat_a__")

    wallet_a = store.get_strategy_wallet("strat_a")
    wallet_b = store.get_strategy_wallet("strat_b")
    assert wallet_a is not None and wallet_a["available_cash"] == 100.0 and wallet_a["reserved_cash"] == 500.0
    assert wallet_b is not None and wallet_b["available_cash"] == 400.0

    # Fill-Update von Alpaca kommt rein (Ausführung zu 495.00 $ -> 5.00 $ Differenz geht zurück an strat_a)
    store.update_order_from_trade_update(
        {
            "id": sent[0].id,
            "client_order_id": sent[0].client_order_id,
            "symbol": "SPY",
            "side": "buy",
            "qty": "1",
            "type": "market",
            "status": "filled",
            "submitted_at": "2026-11-18T17:01:00Z",
            "filled_at": "2026-11-18T17:01:01Z",
            "filled_avg_price": "495.00",
        }
    )
    broker.broker_qty = 1.0

    wallet_a_after = store.get_strategy_wallet("strat_a")
    assert wallet_a_after is not None
    assert wallet_a_after["reserved_cash"] == 0.0
    assert wallet_a_after["available_cash"] == 105.0
    assert store.get_strategy_position("strat_a", "SPY")["qty"] == 1.0

    # strat_b versucht SPY zu verkaufen -> muss blockiert werden, weil die Aktie strat_a gehört!
    strat_a.next_side = "HOLD"
    strat_b.next_side = "SELL"
    sent_sell = await runner.handle_bar(bar)
    assert len(sent_sell) == 0