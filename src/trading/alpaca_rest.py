import asyncio
import logging
from typing import Any, Literal

import httpx

from trading.config import AppConfig
from trading.models import Order, Position, Quote

logger = logging.getLogger(__name__)


class AlpacaApiError(Exception):
    """Fehler bei der Kommunikation mit der Alpaca REST-API."""


class AlpacaRest:
    def __init__(self, config: AppConfig) -> None:
        self._base_url = config.base_url
        self._data_base_url = config.data_base_url
        self._headers = {
            "APCA-API-KEY-ID": config.secrets.alpaca_api_key.get_secret_value(),
            "APCA-API-SECRET-KEY": config.secrets.alpaca_api_secret.get_secret_value(),
            "Accept": "application/json",
        }
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "AlpacaRest":
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers=self._headers,
            timeout=10.0,
        )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        allow_404: bool = False,
        **kwargs: Any,
    ) -> Any:
        if self._client is None:
            raise RuntimeError("AlpacaRest muss als 'async with'-Kontext verwendet werden.")

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                response = await self._client.request(method, path, **kwargs)

                if response.status_code == 404 and allow_404:
                    return None

                if response.status_code == 429:
                    retry_after = float(response.headers.get("Retry-After", 2.0))
                    logger.warning("Rate Limit (429) auf %s. Warte %.1fs...", path, retry_after)
                    await asyncio.sleep(retry_after)
                    continue

                if response.status_code >= 500:
                    if attempt < max_retries:
                        wait = 2 ** (attempt - 1)
                        logger.warning(
                            "Alpaca Serverfehler %s auf %s (Versuch %d/%d). Retry in %ds...",
                            response.status_code,
                            path,
                            attempt,
                            max_retries,
                            wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                    raise AlpacaApiError(f"Alpaca Serverfehler {response.status_code} auf {path}")

                if response.status_code >= 400:
                    logger.error("Alpaca Clientfehler %s auf %s: %s", response.status_code, path, response.text)
                    raise AlpacaApiError(f"HTTP {response.status_code}: {response.text}")

                if response.status_code == 204 or not response.content:
                    return None

                return response.json()

            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt < max_retries:
                    wait = 2 ** (attempt - 1)
                    logger.warning("Netzwerk-/Timeout-Fehler auf %s (%s). Retry in %ds...", path, exc, wait)
                    await asyncio.sleep(wait)
                    continue
                raise AlpacaApiError(f"Verbindung zu Alpaca fehlgeschlagen: {exc}") from exc

        raise AlpacaApiError(f"Maximale Wiederholungen für {path} erreicht.")

    async def get_account(self) -> dict[str, Any]:
        return await self._request("GET", "/v2/account")

    async def get_clock(self) -> dict[str, Any]:
        return await self._request("GET", "/v2/clock")

    async def get_positions(self) -> list[Position]:
        data = await self._request("GET", "/v2/positions")
        return [Position.from_alpaca(item) for item in data]

    async def get_position(self, symbol: str) -> Position | None:
        clean_symbol = symbol.upper()
        data = await self._request("GET", f"/v2/positions/{clean_symbol}", allow_404=True)
        if data is None:
            return None
        return Position.from_alpaca(data)

    async def get_orders(self, status: str = "open", limit: int = 50) -> list[Order]:
        data = await self._request("GET", "/v2/orders", params={"status": status, "limit": limit})
        return [Order.from_alpaca(item) for item in data]

    async def cancel_all_orders(self) -> list[dict[str, Any]]:
        """Storniert alle offenen Orders im Paper-Account."""
        data = await self._request("DELETE", "/v2/orders")
        if isinstance(data, list):
            return data
        return []

    async def submit_market_order(
        self,
        symbol: str,
        side: Literal["buy", "sell"],
        qty: int,
        client_order_id: str,
    ) -> Order:
        payload = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": side.lower(),
            "type": "market",
            "time_in_force": "day",
            "client_order_id": client_order_id[:48],
        }
        data = await self._request("POST", "/v2/orders", json=payload)
        return Order.from_alpaca(data)

    async def get_latest_quote(self, symbol: str) -> Quote:
        clean_symbol = symbol.upper()
        url = f"{self._data_base_url}/v2/stocks/{clean_symbol}/quotes/latest"
        data = await self._request("GET", url, params={"feed": "iex"})
        return Quote.from_alpaca(data["quote"], symbol=clean_symbol)