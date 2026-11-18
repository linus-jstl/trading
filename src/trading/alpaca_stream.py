import asyncio
from collections.abc import Awaitable, Callable
import inspect
import json
import logging
from typing import Any

import websockets
from websockets.exceptions import WebSocketException

from trading.config import AppConfig
from trading.models import Bar

logger = logging.getLogger(__name__)

BarCallback = Callable[[Bar], Awaitable[None] | None]


class AlpacaStreamError(Exception):
    """Allgemeiner Fehler im Alpaca-Datenstream."""


class AlpacaStreamAuthError(AlpacaStreamError):
    """Authentifizierung am Datenstream fehlgeschlagen (kein Retry sinnvoll)."""


class AlpacaStream:
    """Asynchroner WebSocket-Client für Alpaca Minutenkerzen (IEX)."""

    def __init__(
        self,
        config: AppConfig,
        on_bar: BarCallback | None = None,
        connect_fn: Callable[..., Any] | None = None,
        base_backoff: float = 1.0,
        max_backoff: float = 60.0,
    ) -> None:
        self._url = config.stream_url
        self._api_key = config.secrets.alpaca_api_key.get_secret_value()
        self._api_secret = config.secrets.alpaca_api_secret.get_secret_value()
        self._symbols = [s.upper() for s in config.all_symbols]
        self._on_bar = on_bar
        self._connect_fn = connect_fn or websockets.connect
        self._base_backoff = base_backoff
        self._max_backoff = max_backoff

        self.latest_bars: dict[str, Bar] = {}
        self.is_connected: bool = False
        self._stop_event = asyncio.Event()

    def stop(self) -> None:
        """Signalisiert dem Stream ein sauberes Beenden."""
        self._stop_event.set()

    async def run(self) -> None:
        """Hält die WebSocket-Verbindung dauerhaft offen (inkl. Reconnect mit Backoff)."""
        backoff = self._base_backoff

        while not self._stop_event.is_set():
            try:
                logger.info("Verbinde mit Alpaca Datenstream (%s)...", self._url)
                async with self._connect_fn(
                    self._url,
                    ping_interval=20.0,
                    ping_timeout=20.0,
                ) as ws:
                    await self._authenticate(ws)
                    await self._subscribe(ws)

                    self.is_connected = True
                    backoff = self._base_backoff
                    logger.info("Alpaca Stream bereit. Abonnierte Symbole (bars): %s", self._symbols)

                    await self._listen(ws)

            except AlpacaStreamAuthError:
                self.is_connected = False
                raise
            except (WebSocketException, OSError, AlpacaStreamError) as exc:
                self.is_connected = False
                if self._stop_event.is_set():
                    break
                logger.warning("Stream-Verbindung unterbrochen (%s). Reconnect in %.1fs...", exc, backoff)
                await self._sleep_interruptible(backoff)
                backoff = min(backoff * 2, self._max_backoff)
            finally:
                self.is_connected = False

        logger.info("Alpaca Datenstream beendet.")

    async def _authenticate(self, ws: Any) -> None:
        greeting_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        greeting = self._decode_messages(greeting_raw)
        if not any(m.get("T") == "success" and m.get("msg") == "connected" for m in greeting):
            raise AlpacaStreamError(f"Unerwartete Begrüßung vom Stream: {greeting}")

        auth_payload = {
            "action": "auth",
            "key": self._api_key,
            "secret": self._api_secret,
        }
        await ws.send(json.dumps(auth_payload))

        auth_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        auth_msgs = self._decode_messages(auth_raw)
        for msg in auth_msgs:
            if msg.get("T") == "error":
                raise AlpacaStreamAuthError(
                    f"Alpaca Stream Auth fehlgeschlagen (Code {msg.get('code')}): {msg.get('msg')}"
                )
        if not any(m.get("T") == "success" and m.get("msg") == "authenticated" for m in auth_msgs):
            raise AlpacaStreamError(f"Unerwartete Auth-Antwort: {auth_msgs}")

    async def _subscribe(self, ws: Any) -> None:
        sub_payload = {
            "action": "subscribe",
            "bars": self._symbols,
        }
        await ws.send(json.dumps(sub_payload))

        sub_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        sub_msgs = self._decode_messages(sub_raw)
        for msg in sub_msgs:
            if msg.get("T") == "error":
                raise AlpacaStreamError(f"Abo-Fehler (Code {msg.get('code')}): {msg.get('msg')}")
            if msg.get("T") == "subscription":
                logger.debug("Aktive Stream-Abos bestätigt: %s", msg)

    async def _listen(self, ws: Any) -> None:
        while not self._stop_event.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            for msg in self._decode_messages(raw):
                await self._dispatch_message(msg)

    async def _dispatch_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("T")

        if msg_type == "b":
            bar = Bar.from_alpaca(msg)
            self.latest_bars[bar.symbol] = bar
            logger.debug(
                "Bar empfangen: %s @ %s | O=%.2f H=%.2f L=%.2f C=%.2f V=%d",
                bar.symbol,
                bar.timestamp.isoformat(),
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
            )
            if self._on_bar is not None:
                result = self._on_bar(bar)
                if inspect.isawaitable(result):
                    await result
        elif msg_type == "error":
            logger.error("Alpaca Stream-Fehler (Code %s): %s", msg.get("code"), msg.get("msg"))
        else:
            logger.debug("Sonstige Stream-Nachricht: %s", msg)

    @staticmethod
    def _decode_messages(raw: str | bytes) -> list[dict[str, Any]]:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            return [data]
        return []

    async def _sleep_interruptible(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass