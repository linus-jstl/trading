import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr
import pytest

from trading.config import AppConfig, SecretsConfig, StrategyConfig
from trading.models import Bar, Order, Position, Signal
from trading.runner import ManagedStrategy, Runner
from trading.store import TradingStore
from trading.strategy import Strategy
from trading.trade_stream import AlpacaTradeStream


def _make_config(db_path: Path) -> AppConfig:
    return AppConfig(
        symbols=["SPY"],
        order_qty=1,
        max_position_qty=5,
        log_level="DEBUG",
        log_file=None,
        db_path=str(db_path),
        strategy=StrategyConfig(name="sma_cross", fast=2, slow=3),
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )


class AlwaysBuyStrategy(Strategy):
    name = "always_buy"

    def on_bar(self, bar: Bar, current_qty: float) -> Signal:
        return Signal(symbol=bar.symbol, side="BUY", reason="Testkauf", timestamp=bar.timestamp)


class DummyRest:
    def __init__(self) -> None:
        self.submitted: list[str] = []

    async def get_clock(self) -> dict[str, Any]:
        return {"is_open": True}

    async def get_position(self, symbol: str) -> Position | None:
        return None

    async def get_orders(self, status: str = "open", limit: int = 50) -> list[Order]:
        return []

    async def submit_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
    ) -> Order:
        self.submitted.append(client_order_id)
        return Order(
            id="ord-999",
            client_order_id=client_order_id,
            symbol=symbol,
            side=side,
            qty=float(qty),
            type="market",
            status="accepted",
            submitted_at=datetime(2026, 11, 18, 16, 0, 0, tzinfo=timezone.utc),
        )


def test_store_uses_wal_mode_and_persists_halt(tmp_path: Path) -> None:
    store = TradingStore(tmp_path / "trading.db")
    with store._connect() as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(mode).lower() == "wal"

    assert store.is_halted() == (False, None)
    store.set_halted(True, reason="Wartung")
    assert store.is_halted() == (True, "Wartung")

    store.set_halted(False)
    assert store.is_halted() == (False, None)


@pytest.mark.asyncio
async def test_runner_respects_soft_halt_and_resumes(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path / "trading.db")
    store = TradingStore(cfg.db_path)
    store.sync_strategy_wallet("sma_cross", "sma_cross", 10000.0)
    rest = DummyRest()
    runner = Runner(
        cfg,
        rest,
        [ManagedStrategy(cfg.strategies[0], AlwaysBuyStrategy())],
        store,
    )

    bar = Bar(
        symbol="SPY",
        timestamp=datetime(2026, 11, 18, 16, 1, 0, tzinfo=timezone.utc),
        open=580.0,
        high=581.0,
        low=579.5,
        close=580.5,
        volume=1000,
    )

    store.set_halted(True, reason="Test-Halt")
    assert await runner.handle_bar(bar) == []
    assert len(rest.submitted) == 0

    store.set_halted(False)
    orders = await runner.handle_bar(bar)
    assert len(orders) == 1
    assert len(rest.submitted) == 1
    saved_orders = store.get_recent_orders()
    assert len(saved_orders) == 1
    assert saved_orders[0]["id"] == "ord-999"


class FakeTradeWebSocket:
    def __init__(self, frames: list[bytes]) -> None:
        self._frames = list(frames)

    async def __aenter__(self) -> "FakeTradeWebSocket":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def send(self, payload: str) -> None:
        return None

    async def recv(self) -> bytes:
        if not self._frames:
            await asyncio.sleep(0.05)
            raise asyncio.TimeoutError
        return self._frames.pop(0)


@pytest.mark.asyncio
async def test_trade_stream_updates_order_fill_in_sqlite(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path / "trading.db")
    store = TradingStore(cfg.db_path)

    stream: AlpacaTradeStream
    frames = [
        json.dumps({"stream": "authorization", "data": {"status": "authorized"}}).encode(),
        json.dumps({"stream": "listening", "data": {"streams": ["trade_updates"]}}).encode(),
        json.dumps(
            {
                "stream": "trade_updates",
                "data": {
                    "event": "fill",
                    "order": {
                        "id": "ord-fill-1",
                        "client_order_id": "cid-fill-1",
                        "symbol": "SPY",
                        "side": "buy",
                        "qty": "1",
                        "type": "market",
                        "status": "filled",
                        "submitted_at": "2026-11-18T16:00:00Z",
                        "filled_at": "2026-11-18T16:00:01Z",
                        "filled_avg_price": "580.42",
                    },
                },
            }
        ).encode(),
    ]

    def fake_connect(*args: Any, **kwargs: Any) -> FakeTradeWebSocket:
        return FakeTradeWebSocket(frames)

    stream = AlpacaTradeStream(cfg, store=store, connect_fn=fake_connect, base_backoff=0.01)

    async def stop_after_fill() -> None:
        for _ in range(50):
            orders = store.get_recent_orders()
            if orders and orders[0]["status"] == "filled":
                stream.stop()
                return
            await asyncio.sleep(0.02)
        stream.stop()

    await asyncio.wait_for(asyncio.gather(stream.run(), stop_after_fill()), timeout=2.0)

    orders = store.get_recent_orders()
    assert len(orders) == 1
    assert orders[0]["status"] == "filled"
    assert orders[0]["filled_avg_price"] == 580.42