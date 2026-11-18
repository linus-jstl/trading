from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import SecretStr
from pathlib import Path
import pytest

from trading.config import AppConfig, SecretsConfig, StrategyConfig
from trading.models import Bar, Order, Position, Signal, SignalSide
from trading.runner import Runner
from trading.strategies.sma_cross import SmaCrossStrategy
from trading.strategy import Strategy
from trading.store import TradingStore


def _make_config(order_qty: int = 2, max_position_qty: int = 5) -> AppConfig:
    return AppConfig(
        symbols=["SPY"],
        order_qty=order_qty,
        max_position_qty=max_position_qty,
        log_level="DEBUG",
        log_file=None,
        strategy=StrategyConfig(name="sma_cross", fast=2, slow=3),
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )


def _make_bar(close: float = 500.0, minute: int = 31) -> Bar:
    return Bar(
        symbol="SPY",
        timestamp=datetime(2026, 11, 18, 15, minute, 0, tzinfo=timezone.utc),
        open=close,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=1000,
    )


class FixedSignalStrategy(Strategy):
    name = "fixed_test"

    def __init__(self, side: SignalSide) -> None:
        self._side = side

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        return Signal(symbol=bar.symbol, side=self._side, reason="Testsignal", timestamp=bar.timestamp)


class FakeRestClient:
    def __init__(
        self,
        is_open: bool = True,
        position_qty: float = 0.0,
        open_orders: list[Order] | None = None,
    ) -> None:
        self.is_open = is_open
        self.position_qty = position_qty
        self.open_orders = open_orders or []
        self.submitted_orders: list[dict[str, Any]] = []

    async def get_clock(self) -> dict[str, Any]:
        return {"is_open": self.is_open}

    async def get_position(self, symbol: str) -> Position | None:
        if self.position_qty <= 0:
            return None
        return Position(
            symbol=symbol,
            qty=self.position_qty,
            avg_entry_price=500.0,
            market_value=500.0 * self.position_qty,
            unrealized_pl=0.0,
        )

    async def get_orders(self, status: str = "open", limit: int = 50) -> list[Order]:
        return list(self.open_orders)

    async def submit_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
    ) -> Order:
        self.submitted_orders.append(
            {"symbol": symbol, "side": side, "qty": qty, "client_order_id": client_order_id}
        )
        return Order(
            id="ord-123",
            client_order_id=client_order_id,
            symbol=symbol,
            side=side,
            qty=float(qty),
            type="market",
            status="accepted",
            submitted_at=datetime(2026, 11, 18, 15, 31, 0, tzinfo=timezone.utc),
        )


@pytest.mark.asyncio
async def test_runner_ignores_bar_when_market_closed(tmp_path: Path) -> None:
    rest = FakeRestClient(is_open=False)
    runner = Runner(_make_config(), rest, FixedSignalStrategy("BUY"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is None
    assert len(rest.submitted_orders) == 0


@pytest.mark.asyncio
async def test_runner_submits_buy_order_within_limit(tmp_path: Path) -> None:
    rest = FakeRestClient(is_open=True, position_qty=2.0)
    runner = Runner(_make_config(order_qty=2, max_position_qty=5), rest, FixedSignalStrategy("BUY"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is not None
    assert rest.submitted_orders[0]["side"] == "buy"
    assert rest.submitted_orders[0]["qty"] == 2


@pytest.mark.asyncio
async def test_runner_blocks_buy_exceeding_max_position(tmp_path: Path) -> None:
    rest = FakeRestClient(is_open=True, position_qty=4.0)
    runner = Runner(_make_config(order_qty=2, max_position_qty=5), rest, FixedSignalStrategy("BUY"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is None
    assert len(rest.submitted_orders) == 0


@pytest.mark.asyncio
async def test_runner_blocks_sell_without_position(tmp_path: Path) -> None:
    rest = FakeRestClient(is_open=True, position_qty=0.0)
    runner = Runner(_make_config(order_qty=2, max_position_qty=5), rest, FixedSignalStrategy("SELL"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is None
    assert len(rest.submitted_orders) == 0


@pytest.mark.asyncio
async def test_runner_caps_sell_qty_to_held_position(tmp_path: Path) -> None:
    rest = FakeRestClient(is_open=True, position_qty=1.0)
    runner = Runner(_make_config(order_qty=5, max_position_qty=10), rest, FixedSignalStrategy("SELL"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is not None
    assert rest.submitted_orders[0]["side"] == "sell"
    assert rest.submitted_orders[0]["qty"] == 1


@pytest.mark.asyncio
async def test_runner_blocks_when_open_order_exists(tmp_path: Path) -> None:
    existing = Order(
        id="open-1",
        client_order_id="cid-1",
        symbol="SPY",
        side="buy",
        qty=1.0,
        type="market",
        status="new",
        submitted_at=datetime(2026, 11, 18, 15, 30, 0, tzinfo=timezone.utc),
    )
    rest = FakeRestClient(is_open=True, position_qty=0.0, open_orders=[existing])
    runner = Runner(_make_config(), rest, FixedSignalStrategy("BUY"), TradingStore(tmp_path / "test.db"))

    result = await runner.handle_bar(_make_bar())
    assert result is None
    assert len(rest.submitted_orders) == 0


def test_sma_cross_strategy_signals() -> None:
    strat = SmaCrossStrategy(fast=2, slow=3)
    # 1. & 2. Bar: Warm-up -> HOLD
    assert strat.on_bar(_make_bar(100.0, 1), current_qty=0).side == "HOLD"
    assert strat.on_bar(_make_bar(98.0, 2), current_qty=0).side == "HOLD"
    # 3. Bar: fast=(98+96)/2=97, slow=(100+98+96)/3=98 -> diff=-1 (initial) -> HOLD
    assert strat.on_bar(_make_bar(96.0, 3), current_qty=0).side == "HOLD"
    # 4. Bar: fast=(96+104)/2=100, slow=(98+96+104)/3=99.33 -> diff=+0.67 (Bullish Cross!) -> BUY
    assert strat.on_bar(_make_bar(104.0, 4), current_qty=0).side == "BUY"
    # 5. Bar: fast=(104+90)/2=97, slow=(96+104+90)/3=96.67 -> diff=+0.33 -> HOLD
    assert strat.on_bar(_make_bar(90.0, 5), current_qty=1).side == "HOLD"
    # 6. Bar: fast=(90+88)/2=89, slow=(104+90+88)/3=94 -> diff=-5 (Bearish Cross!) -> SELL
    assert strat.on_bar(_make_bar(88.0, 6), current_qty=1).side == "SELL"