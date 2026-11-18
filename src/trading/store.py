from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from trading.models import Order, Signal


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TradingStore:
    """SQLite-Persistenz im WAL-Modus für Bot-Zustand, Signale, Orders und Events."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    executed INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    submitted_at TEXT NOT NULL,
                    filled_at TEXT,
                    filled_avg_price REAL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_orders_submitted ON orders(submitted_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(id DESC);
                """
            )

            conn.execute(
                """
                INSERT OR IGNORE INTO bot_state (key, value, updated_at)
                VALUES ('halted', '0', ?)
                """,
                (_utc_now_iso(),),
            )

    def is_halted(self) -> tuple[bool, str | None]:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM bot_state WHERE key = 'halted'").fetchone()
            halted = bool(row and row["value"] == "1")
            if not halted:
                return False, None
            reason_row = conn.execute("SELECT value FROM bot_state WHERE key = 'halt_reason'").fetchone()
            return True, (reason_row["value"] if reason_row else None)

    def set_halted(self, halted: bool, reason: str | None = None) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_state (key, value, updated_at)
                VALUES ('halted', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                ("1" if halted else "0", now),
            )
            if halted and reason:
                conn.execute(
                    """
                    INSERT INTO bot_state (key, value, updated_at)
                    VALUES ('halt_reason', ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (reason, now),
                )
            elif not halted:
                conn.execute("DELETE FROM bot_state WHERE key = 'halt_reason'")

    def record_signal(self, signal: Signal, strategy_name: str, executed: bool = False) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO signals (timestamp, strategy, symbol, side, reason, executed)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.timestamp.isoformat(),
                    strategy_name,
                    signal.symbol,
                    signal.side,
                    signal.reason,
                    1 if executed else 0,
                ),
            )

    def upsert_order(self, order: Order) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO orders (
                    id, client_order_id, symbol, side, qty, type, status,
                    submitted_at, filled_at, filled_avg_price, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    filled_at = COALESCE(excluded.filled_at, orders.filled_at),
                    filled_avg_price = COALESCE(excluded.filled_avg_price, orders.filled_avg_price),
                    updated_at = excluded.updated_at
                """,
                (
                    order.id,
                    order.client_order_id,
                    order.symbol,
                    order.side,
                    order.qty,
                    order.type,
                    order.status,
                    order.submitted_at.isoformat(),
                    order.filled_at.isoformat() if order.filled_at else None,
                    order.filled_avg_price,
                    now,
                ),
            )

    def update_order_from_trade_update(self, order_payload: dict[str, Any]) -> None:
        order = Order.from_alpaca(order_payload)
        self.upsert_order(order)

    def get_recent_orders(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM orders ORDER BY submitted_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def record_event(self, event_type: str, message: str, level: str = "INFO") -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO events (timestamp, level, event_type, message)
                VALUES (?, ?, ?, ?)
                """,
                (_utc_now_iso(), level.upper(), event_type, message),
            )

    def get_recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]