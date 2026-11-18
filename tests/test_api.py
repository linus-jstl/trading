from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import SecretStr

from trading.api import create_app
from trading.config import ApiConfig, AppConfig, SecretsConfig, StrategyInstanceConfig
from trading.controller import TradingController


def _make_api_controller(tmp_path: Path) -> TradingController:
    cfg = AppConfig(
        symbols=["SPY"],
        db_path=str(tmp_path / "api.db"),
        api=ApiConfig(enabled=True, host="127.0.0.1", port=8000),
        strategies=[
            StrategyInstanceConfig(id="strat_a", type="sma_cross", budget=6000.0, symbols=["SPY"]),
            StrategyInstanceConfig(id="strat_b", type="sma_cross", budget=4000.0, symbols=["SPY"]),
        ],
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
            api_token=SecretStr("super_geheimer_test_token_12345"),
        ),
    )
    return TradingController(cfg)


def test_api_auth_and_strategy_controls(tmp_path: Path) -> None:
    controller = _make_api_controller(tmp_path)
    client = TestClient(create_app(controller))
    headers = {"Authorization": "Bearer super_geheimer_test_token_12345"}

    assert client.get("/health").status_code == 200

    assert client.get("/api/v1/strategies").status_code == 401
    assert client.get("/api/v1/strategies", headers={"Authorization": "Bearer falsch"}).status_code == 401

    res = client.get("/api/v1/strategies", headers=headers)
    assert res.status_code == 200
    assert len(res.json()) == 2

    res_budget = client.patch(
        "/api/v1/strategies/strat_a/budget",
        json={"budget": 7500.0},
        headers=headers,
    )
    assert res_budget.status_code == 200
    assert res_budget.json()["allocated_budget"] == 7500.0

    res_toggle = client.patch(
        "/api/v1/strategies/strat_b/enabled",
        json={"enabled": False},
        headers=headers,
    )
    assert res_toggle.status_code == 200
    assert res_toggle.json()["enabled"] == 0

    assert client.post("/api/v1/bot/resume", headers=headers).status_code == 200
    events = client.get("/api/v1/events", headers=headers).json()
    assert any(e["event_type"] == "RESUME" for e in events)