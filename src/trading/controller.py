from typing import Any, Literal
from uuid import uuid4

from trading.alpaca_rest import AlpacaRest
from trading.alpaca_stream import AlpacaStream, BarCallback
from trading.config import AppConfig
from trading.models import Order, Position, Quote
from trading.runner import Runner
from trading.strategies.sma_cross import SmaCrossStrategy


class TradingController:
    """Zentrale Steuerungsschicht zwischen Schnittstellen (CLI/API) und Broker-Logik."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config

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
            return await rest.submit_market_order(
                symbol=symbol,
                side=side,
                qty=qty,
                client_order_id=client_order_id,
            )

    async def stream_bars(self, on_bar: BarCallback | None = None) -> None:
        stream = AlpacaStream(self.config, on_bar=on_bar)
        await stream.run()

    async def run_bot(self) -> None:
        strategy = SmaCrossStrategy(
            fast=self.config.strategy.fast,
            slow=self.config.strategy.slow,
            name=self.config.strategy.name,
        )
        async with AlpacaRest(self.config) as rest:
            runner = Runner(self.config, rest, strategy)
            stream = AlpacaStream(self.config, on_bar=runner.handle_bar)
            await stream.run()