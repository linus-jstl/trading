import asyncio
from collections.abc import Callable
import json
import logging
from typing import Any

import websockets
from websockets.exceptions import WebSocketException

from trading.alpaca_stream import AlpacaStreamAuthError, AlpacaStreamError
from trading.config import AppConfig
from trading.store import TradingStore

logger = logging.getLogger(__name__)


class AlpacaTradeStream:
    """Echtzeit-WebSocket für Order-Statusänderungen (trade_updates)."""

    def __init__(
        self,
        config: AppConfig,
        store: TradingStore,
        connect_fn: Callable[..., Any] | None = None,
        base_backoff: float = 1.0,
        max_backoff: float = 60.0,
    ) -> None:
        self._url = config.trade_stream_url
        self._api_key = config.secrets.alpaca_api_key.get_secret_value()
        self._api_secret = config.secrets.alpaca_api_secret.get_secret_value()
        self._store = store
        self._connect_fn = connect_fn or websockets.connect
        self._base_backoff = base_backoff
        self._max_backoff = max_backoff

        self.is_connected: bool = False
        self._stop_event = asyncio.Event()

    def stop(self) -> None:
        self._stop_event.set()

    async def run(self) -> None:
        backoff = self._base_backoff

        while not self._stop_event.is_set():
            try:
                logger.info("Verbinde mit Alpaca Trade-Updates-Stream (%s)...", self._url)
                async with self._connect_fn(
                    self._url,
                    ping_interval=20.0,
                    ping_timeout=20.0,
                ) as ws:
                    await self._authenticate(ws)
                    await self._listen_updates(ws)

                    self.is_connected = True
                    backoff = self._base_backoff
                    logger.info("Alpaca Trade-Updates-Stream aktiv (trade_updates).")

                    await self._receive_loop(ws)

            except AlpacaStreamAuthError:
                self.is_connected = False
                raise
            except (WebSocketException, OSError, AlpacaStreamError) as exc:
                self.is_connected = False
                if self._stop_event.is_set():
                    break
                logger.warning("Trade-Updates-Stream unterbrochen (%s). Reconnect in %.1fs...", exc, backoff)
                await self._sleep_interruptible(backoff)
                backoff = min(backoff * 2, self._max_backoff)
            finally:
                self.is_connected = False

        logger.info("Alpaca Trade-Updates-Stream beendet.")

    async def _authenticate(self, ws: Any) -> None:
        auth_payload = {
            "action": "auth",
            "key": self._api_key,
            "secret": self._api_secret,
        }
        await ws.send(json.dumps(auth_payload))

        raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        msg = self._decode_frame(raw)
        data = msg.get("data", {})
        if msg.get("stream") != "authorization" or data.get("status") != "authorized":
            raise AlpacaStreamAuthError(f"Trade-Stream Auth fehlgeschlagen: {msg}")

    async def _listen_updates(self, ws: Any) -> None:
        listen_payload = {
            "action": "listen",
            "data": {"streams": ["trade_updates"]},
        }
        await ws.send(json.dumps(listen_payload))

        raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        msg = self._decode_frame(raw)
        streams = msg.get("data", {}).get("streams", [])
        if msg.get("stream") != "listening" or "trade_updates" not in streams:
            raise AlpacaStreamError(f"Unerwartete Listen-Antwort: {msg}")

    async def _receive_loop(self, ws: Any) -> None:
        while not self._stop_event.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            msg = self._decode_frame(raw)
            if msg.get("stream") == "trade_updates":
                await self._handle_trade_update(msg.get("data", {}))

    async def _handle_trade_update(self, data: dict[str, Any]) -> None:
        event = str(data.get("event", "unknown"))
        order_data = data.get("order")
        if isinstance(order_data, dict):
            self._store.update_order_from_trade_update(order_data)
            symbol = order_data.get("symbol", "?")
            side = str(order_data.get("side", "?")).upper()
            qty = order_data.get("qty", "?")
            status = order_data.get("status", "?")
            fill_price = order_data.get("filled_avg_price")
            price_info = f" @ {fill_price} $" if fill_price else ""
            summary = f"Trade-Update [{event}]: {side} {qty} {symbol} -> {status}{price_info}"
            logger.info(summary)
            self._store.record_event("TRADE_UPDATE", summary)

    @staticmethod
    def _decode_frame(raw: str | bytes) -> dict[str, Any]:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
        return {}

    async def _sleep_interruptible(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass