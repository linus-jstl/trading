import asyncio
from datetime import timezone
import json
from typing import Any

from pydantic import SecretStr
import pytest
from websockets.exceptions import ConnectionClosedError

from trading.alpaca_stream import AlpacaStream
from trading.config import AppConfig, SecretsConfig, StrategyConfig
from trading.models import Bar


def _make_config() -> AppConfig:
    return AppConfig(
        symbols=["SPY", "QQQ"],
        order_qty=1,
        max_position_qty=10,
        log_level="DEBUG",
        log_file=None,
        strategy=StrategyConfig(name="sma_cross", fast=10, slow=30),
        secrets=SecretsConfig(
            alpaca_api_key=SecretStr("test_key_123"),
            alpaca_api_secret=SecretStr("test_secret_123"),
        ),
    )


class FakeWebSocket:
    """Simuliert eine Alpaca-WebSocket-Sitzung für Tests."""

    def __init__(self, incoming_messages: list[str | Exception]) -> None:
        self._incoming = list(incoming_messages)
        self.sent: list[dict[str, Any]] = []

    async def __aenter__(self) -> "FakeWebSocket":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        if not self._incoming:
            await asyncio.sleep(0.05)
            raise asyncio.TimeoutError
        item = self._incoming.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_bar_from_alpaca_parses_utc_and_nanoseconds() -> None:
    raw = {
        "T": "b",
        "S": "SPY",
        "o": 580.1,
        "h": 580.5,
        "l": 579.9,
        "c": 580.25,
        "v": 4200,
        "t": "2026-11-18T15:31:00.123456789Z",
    }
    bar = Bar.from_alpaca(raw)
    assert bar.symbol == "SPY"
    assert bar.close == 580.25
    assert bar.volume == 4200
    assert bar.timestamp.tzinfo == timezone.utc
    assert bar.timestamp.minute == 31


@pytest.mark.asyncio
async def test_stream_authenticates_subscribes_and_reconnects() -> None:
    received_bars: list[Bar] = []

    ws1 = FakeWebSocket(
        [
            json.dumps([{"T": "success", "msg": "connected"}]),
            json.dumps([{"T": "success", "msg": "authenticated"}]),
            json.dumps([{"T": "subscription", "bars": ["SPY", "QQQ"]}]),
            json.dumps(
                [
                    {
                        "T": "b",
                        "S": "SPY",
                        "o": 580.0,
                        "h": 581.0,
                        "l": 579.5,
                        "c": 580.8,
                        "v": 1500,
                        "t": "2026-11-18T15:31:00Z",
                    }
                ]
            ),
            ConnectionClosedError(None, None),
        ]
    )

    ws2 = FakeWebSocket(
        [
            json.dumps([{"T": "success", "msg": "connected"}]),
            json.dumps([{"T": "success", "msg": "authenticated"}]),
            json.dumps([{"T": "subscription", "bars": ["SPY", "QQQ"]}]),
            json.dumps(
                [
                    {
                        "T": "b",
                        "S": "QQQ",
                        "o": 500.0,
                        "h": 500.5,
                        "l": 499.8,
                        "c": 500.2,
                        "v": 900,
                        "t": "2026-11-18T15:32:00Z",
                    }
                ]
            ),
        ]
    )

    sessions = [ws1, ws2]

    def fake_connect(*args: Any, **kwargs: Any) -> FakeWebSocket:
        return sessions.pop(0)

    stream: AlpacaStream

    def on_bar(bar: Bar) -> None:
        received_bars.append(bar)
        if len(received_bars) == 2:
            stream.stop()

    stream = AlpacaStream(
        config=_make_config(),
        on_bar=on_bar,
        connect_fn=fake_connect,
        base_backoff=0.01,
        max_backoff=0.05,
    )

    await asyncio.wait_for(stream.run(), timeout=2.0)

    assert len(received_bars) == 2
    assert received_bars[0].symbol == "SPY"
    assert received_bars[1].symbol == "QQQ"
    assert stream.latest_bars["SPY"].close == 580.8
    assert stream.latest_bars["QQQ"].close == 500.2
    assert ws1.sent[0]["action"] == "auth"
    assert ws1.sent[1] == {"action": "subscribe", "bars": ["SPY", "QQQ"]}