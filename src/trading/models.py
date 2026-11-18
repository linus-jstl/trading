from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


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
    def from_alpaca(cls, payload: dict[str, Any]) -> "Bar":
        return cls(
            symbol=str(payload["S"]),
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
    def from_alpaca(cls, payload: dict[str, Any]) -> "Quote":
        return cls(
            symbol=str(payload["S"]),
            timestamp=parse_utc_timestamp(str(payload["t"])),
            bid_price=float(payload["bp"]),
            bid_size=int(payload["bs"]),
            ask_price=float(payload["ap"]),
            ask_size=int(payload["as"]),
        )