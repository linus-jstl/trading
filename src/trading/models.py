from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

SignalSide = Literal["BUY", "SELL", "HOLD"]


def parse_utc_timestamp(raw: str) -> datetime:
    """Parst ISO-8601-Zeitstempel von Alpaca (inkl. Nanosekunden) in UTC-aware datetime."""
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"

    if "." in cleaned:
        main_part, rest = cleaned.split(".", 1)
        tz_sign_idx = next((i for i, ch in enumerate(rest) if ch in ("+", "-")), -1)
        if tz_sign_idx != -1:
            frac = rest[:tz_sign_idx][:6]
            tz_part = rest[tz_sign_idx:]
            cleaned = f"{main_part}.{frac}{tz_part}"

    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int

    @classmethod
    def from_alpaca(cls, payload: dict[str, Any], symbol: str | None = None) -> "Bar":
        resolved_symbol = symbol if symbol is not None else str(payload["S"])
        return cls(
            symbol=resolved_symbol,
            timestamp=parse_utc_timestamp(str(payload["t"])),
            open=float(payload["o"]),
            high=float(payload["h"]),
            low=float(payload["l"]),
            close=float(payload["c"]),
            volume=int(payload["v"]),
        )


@dataclass(frozen=True)
class Quote:
    symbol: str
    timestamp: datetime
    bid_price: float
    bid_size: int
    ask_price: float
    ask_size: int

    @classmethod
    def from_alpaca(cls, payload: dict[str, Any], symbol: str | None = None) -> "Quote":
        resolved_symbol = symbol if symbol is not None else str(payload["S"])
        return cls(
            symbol=resolved_symbol,
            timestamp=parse_utc_timestamp(str(payload["t"])),
            bid_price=float(payload["bp"]),
            bid_size=int(payload["bs"]),
            ask_price=float(payload["ap"]),
            ask_size=int(payload["as"]),
        )


@dataclass(frozen=True)
class Signal:
    symbol: str
    side: SignalSide
    reason: str
    timestamp: datetime


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: float
    avg_entry_price: float
    market_value: float
    unrealized_pl: float

    @classmethod
    def from_alpaca(cls, payload: dict[str, Any]) -> "Position":
        return cls(
            symbol=str(payload["symbol"]),
            qty=float(payload["qty"]),
            avg_entry_price=float(payload["avg_entry_price"]),
            market_value=float(payload["market_value"]),
            unrealized_pl=float(payload["unrealized_pl"]),
        )


@dataclass(frozen=True)
class Order:
    id: str
    client_order_id: str
    symbol: str
    side: str
    qty: float
    type: str
    status: str
    submitted_at: datetime
    filled_at: datetime | None = None
    filled_avg_price: float | None = None

    @classmethod
    def from_alpaca(cls, payload: dict[str, Any]) -> "Order":
        filled_at_raw = payload.get("filled_at")
        filled_avg_raw = payload.get("filled_avg_price")
        return cls(
            id=str(payload["id"]),
            client_order_id=str(payload["client_order_id"]),
            symbol=str(payload["symbol"]),
            side=str(payload["side"]),
            qty=float(payload["qty"]),
            type=str(payload["type"]),
            status=str(payload["status"]),
            submitted_at=parse_utc_timestamp(str(payload["submitted_at"])),
            filled_at=parse_utc_timestamp(str(filled_at_raw)) if filled_at_raw else None,
            filled_avg_price=float(filled_avg_raw) if filled_avg_raw is not None else None,
        )