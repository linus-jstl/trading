from datetime import datetime, timezone
from pathlib import Path

from pydantic import SecretStr

from trading.budget_controller import BudgetController
from trading.config import AppConfig, BudgetControllerConfig, SecretsConfig, StrategyInstanceConfig
from trading.models import Order
from trading.store import TradingStore


def _make_rebalance_config(tmp_path: Path, enabled: bool = True) -> AppConfig:
    return AppConfig(
        symbols=["SPY", "AAPL"],
        db_path=str(tmp_path / "rebalance.db"),
        budget_controller=BudgetControllerConfig(enabled=enabled),
        strategies=[
            StrategyInstanceConfig(id="strat_a", type="sma_cross", budget=6000.0, target_pct=60.0, symbols=["SPY"]),
            StrategyInstanceConfig(id="strat_b", type="sma_cross", budget=4000.0, target_pct=40.0, symbols=["AAPL"]),
        ],
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )


def test_budget_controller_rebalances_on_closed_position(tmp_path: Path) -> None:
    cfg = _make_rebalance_config(tmp_path, enabled=True)
    store = TradingStore(cfg.db_path)
    store.sync_strategy_wallet("strat_a", "sma_cross", 6000.0)
    store.sync_strategy_wallet("strat_b", "sma_cross", 4000.0)
    bc = BudgetController(cfg, store)
    assert bc.enabled is True

    # strat_b kauft 5 AAPL @ 200 $ = 1000 $ (Position bleibt offen!)
    store.upsert_order(
        Order(
            id="b-buy-1",
            client_order_id="strat_b__AAPL__1700000000__01",
            symbol="AAPL",
            side="buy",
            qty=5.0,
            type="market",
            status="filled",
            submitted_at=datetime(2026, 11, 18, 16, 0, 0, tzinfo=timezone.utc),
            filled_at=datetime(2026, 11, 18, 16, 0, 1, tzinfo=timezone.utc),
            filled_avg_price=200.0,
        ),
        strategy_id="strat_b",
    )

    # strat_a kauft 10 SPY @ 500 $ = 5000 $ und verkauft sie mit +500 $ Gewinn @ 550 $
    store.upsert_order(
        Order(
            id="a-buy-1",
            client_order_id="strat_a__SPY__1700000010__01",
            symbol="SPY",
            side="buy",
            qty=10.0,
            type="market",
            status="filled",
            submitted_at=datetime(2026, 11, 18, 16, 1, 0, tzinfo=timezone.utc),
            filled_at=datetime(2026, 11, 18, 16, 1, 1, tzinfo=timezone.utc),
            filled_avg_price=500.0,
        ),
        strategy_id="strat_a",
    )
    store.upsert_order(
        Order(
            id="a-sell-1",
            client_order_id="strat_a__SPY__1700000020__02",
            symbol="SPY",
            side="sell",
            qty=10.0,
            type="market",
            status="filled",
            submitted_at=datetime(2026, 11, 18, 16, 2, 0, tzinfo=timezone.utc),
            filled_at=datetime(2026, 11, 18, 16, 2, 1, tzinfo=timezone.utc),
            filled_avg_price=550.0,
        ),
        strategy_id="strat_a",
    )

    # Gesamtwert ist jetzt 10.500 $ -> 60% = 6.300 $ für strat_a, 40% = 4.200 $ für strat_b
    wallet_a = store.get_strategy_wallet("strat_a")
    wallet_b = store.get_strategy_wallet("strat_b")
    assert wallet_a is not None
    assert wallet_b is not None
    assert wallet_a["allocated_budget"] == 6300.0
    assert wallet_a["available_cash"] == 6300.0
    assert wallet_b["allocated_budget"] == 4200.0
    # strat_b hat 1000 $ in AAPL investiert -> 3200 $ frei verfügbar für neue Positionen
    assert wallet_b["available_cash"] == 3200.0


def test_budget_controller_does_nothing_when_disabled(tmp_path: Path) -> None:
    cfg = _make_rebalance_config(tmp_path, enabled=False)
    store = TradingStore(cfg.db_path)
    store.sync_strategy_wallet("strat_a", "sma_cross", 6000.0)
    store.sync_strategy_wallet("strat_b", "sma_cross", 4000.0)
    bc = BudgetController(cfg, store)
    assert bc.enabled is False

    store.upsert_order(
        Order(
            id="a-buy-1",
            client_order_id="strat_a__SPY__1700000010__01",
            symbol="SPY",
            side="buy",
            qty=10.0,
            type="market",
            status="filled",
            submitted_at=datetime(2026, 11, 18, 16, 1, 0, tzinfo=timezone.utc),
            filled_at=datetime(2026, 11, 18, 16, 1, 1, tzinfo=timezone.utc),
            filled_avg_price=500.0,
        ),
        strategy_id="strat_a",
    )
    store.upsert_order(
        Order(
            id="a-sell-1",
            client_order_id="strat_a__SPY__1700000020__02",
            symbol="SPY",
            side="sell",
            qty=10.0,
            type="market",
            status="filled",
            submitted_at=datetime(2026, 11, 18, 16, 2, 0, tzinfo=timezone.utc),
            filled_at=datetime(2026, 11, 18, 16, 2, 1, tzinfo=timezone.utc),
            filled_avg_price=550.0,
        ),
        strategy_id="strat_a",
    )

    # Ohne Ausgleich behält strat_a den gesamten Gewinn für sich
    wallet_a = store.get_strategy_wallet("strat_a")
    wallet_b = store.get_strategy_wallet("strat_b")
    assert wallet_a is not None and wallet_a["available_cash"] == 6500.0
    assert wallet_b is not None and wallet_b["available_cash"] == 4000.0