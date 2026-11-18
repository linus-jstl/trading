from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pydantic import SecretStr
import pytest

from trading.alpaca_rest import AlpacaApiError
from trading.config import AppConfig, SecretsConfig, StrategyInstanceConfig, WarmupConfig
from trading.controller import TradingController
from trading.models import Bar
from trading.runner import ManagedStrategy, Runner
from trading.store import TradingStore
from trading.strategies.sma_cross import SmaCrossStrategy


def _make_bars(symbol: str, closes: list[float], start: datetime | None = None) -> list[Bar]:
    base = start or datetime(2026, 11, 18, 14, 30, 0, tzinfo=timezone.utc)
    return [
        Bar(
            symbol=symbol,
            timestamp=base + timedelta(minutes=i),
            open=price,
            high=price + 0.5,
            low=price - 0.5,
            close=price,
            volume=100 + i,
        )
        for i, price in enumerate(closes)
    ]


def test_bar_from_alpaca_supports_stream_and_rest_payloads() -> None:
    stream_bar = Bar.from_alpaca(
        {
            "S": "SPY",
            "t": "2026-11-18T15:00:00Z",
            "o": 580.0,
            "h": 581.0,
            "l": 579.0,
            "c": 580.5,
            "v": 1200,
        }
    )
    assert stream_bar.symbol == "SPY"
    assert stream_bar.close == 580.5

    rest_bar = Bar.from_alpaca(
        {
            "t": "2026-11-18T15:01:00Z",
            "o": 580.5,
            "h": 582.0,
            "l": 580.0,
            "c": 581.5,
            "v": 900,
        },
        symbol="SPY",
    )
    assert rest_bar.symbol == "SPY"
    assert rest_bar.close == 581.5


def test_store_bars_history_deduplicates_and_orders_chronologically(tmp_path: Path) -> None:
    store = TradingStore(tmp_path / "bars.db")
    bars = _make_bars("SPY", [500.0, 501.0, 502.0, 503.0])

    # Erste 3 als historical speichern, dann überlappend 2 als live speichern
    assert store.save_bars(bars[:3], source="historical") == 3
    assert store.save_bars(bars[2:], source="live") == 2

    recent = store.get_recent_bars("SPY", limit=10)
    assert [b.close for b in recent] == [500.0, 501.0, 502.0, 503.0]

    stats = store.get_bars_stats()
    assert len(stats) == 1
    assert stats[0]["symbol"] == "SPY"
    assert stats[0]["count"] == 4


def test_sma_cross_warmup_eliminates_initial_delay() -> None:
    strategy = SmaCrossStrategy(fast=3, slow=5, name="sma_test")
    # 5 fallende Kerzen -> fast_sma < slow_sma (diff <= 0)
    warmup_bars = _make_bars("SPY", [105.0, 104.0, 103.0, 102.0, 101.0])
    assert strategy.warm_up(warmup_bars) == 5

    # Die allererste Live-Kerze danach löst sofort ein BUY-Signal aus, ohne 5 Minuten zu warten
    live_bar = Bar(
        symbol="SPY",
        timestamp=datetime(2026, 11, 18, 14, 36, 0, tzinfo=timezone.utc),
        open=101.0,
        high=112.0,
        low=101.0,
        close=112.0,
        volume=500,
    )
    signal = strategy.on_bar(live_bar, current_qty=0.0)
    assert signal.side == "BUY"
    assert "Bullish Crossover" in signal.reason


@pytest.mark.asyncio
async def test_controller_warmup_fetches_stores_and_falls_back_on_error(tmp_path: Path) -> None:
    cfg = AppConfig(
        symbols=["SPY"],
        db_path=str(tmp_path / "warmup.db"),
        warmup=WarmupConfig(enabled=True, min_bars=6, lookback_days=3),
        strategies=[
            StrategyInstanceConfig(
                id="sma_1",
                type="sma_cross",
                budget=5000.0,
                symbols=["SPY"],
                params={"fast": 3, "slow": 5},
            )
        ],
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )
    controller = TradingController(cfg)
    strat = SmaCrossStrategy(fast=3, slow=5, name="sma_1")
    managed = [ManagedStrategy(cfg.strategies[0], strat)]

    class FakeHistoricalRest:
        def __init__(self, should_fail: bool = False) -> None:
            self.should_fail = should_fail

        async def get_historical_bars(
            self,
            symbol: str,
            limit: int = 200,
            lookback_days: int = 5,
            timeframe: str = "1Min",
        ) -> list[Bar]:
            if self.should_fail:
                raise AlpacaApiError("Simulierter REST-Ausfall")
            return _make_bars(symbol, [106.0, 105.0, 104.0, 103.0, 102.0, 101.0])

    # 1. Reguläres Warm-up per REST
    counts = await controller.warmup_strategies(FakeHistoricalRest(should_fail=False), managed)
    assert counts == {"SPY": 6}
    assert len(controller.store.get_recent_bars("SPY", limit=10)) == 6

    # 2. Zweiter Start bei REST-Ausfall -> nutzt gespeicherte SQLite-Kerzen als Fallback
    strat_restarted = SmaCrossStrategy(fast=3, slow=5, name="sma_1")
    managed_restarted = [ManagedStrategy(cfg.strategies[0], strat_restarted)]
    counts_fallback = await controller.warmup_strategies(FakeHistoricalRest(should_fail=True), managed_restarted)
    assert counts_fallback == {"SPY": 6}

    live_bar = Bar(
        symbol="SPY",
        timestamp=datetime(2026, 11, 18, 14, 40, 0, tzinfo=timezone.utc),
        open=101.0,
        high=115.0,
        low=101.0,
        close=115.0,
        volume=300,
    )
    assert strat_restarted.on_bar(live_bar, current_qty=0.0).side == "BUY"


@pytest.mark.asyncio
async def test_runner_persists_incoming_live_bars(tmp_path: Path) -> None:
    cfg = AppConfig(
        symbols=["SPY"],
        db_path=str(tmp_path / "live_bars.db"),
        strategies=[
            StrategyInstanceConfig(id="sma_1", type="sma_cross", budget=5000.0, symbols=["SPY"])
        ],
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )
    store = TradingStore(cfg.db_path)

    class ClosedMarketRest:
        async def get_clock(self) -> dict[str, Any]:
            return {"is_open": False}

    runner = Runner(cfg, ClosedMarketRest(), [], store)  # type: ignore[arg-type]
    bar = _make_bars("SPY", [580.25])[0]
    await runner.handle_bar(bar)

    stored = store.get_recent_bars("SPY", limit=5)
    assert len(stored) == 1
    assert stored[0].close == 580.25