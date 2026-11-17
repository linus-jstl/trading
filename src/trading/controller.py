from typing import Any

from trading.alpaca_rest import AlpacaRest
from trading.config import AppConfig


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
