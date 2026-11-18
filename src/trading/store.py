from collections.abc import Callable, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from trading.models import Order, Signal, Bar


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def extract_strategy_id_from_client_order_id(client_order_id: str) -> str | None:
    """Liest die strategy_id aus dem Format '<strategy_id>__<symbol>__<ts>__<rand>'."""
    if "__" not in client_order_id:
        return None
    prefix = client_order_id.split("__", 1)[0].strip()
    return prefix or None


class TradingStore:
    """SQLite-Persistenz im WAL-Modus für Bot-Zustand, Wallets, Signale, Orders und Events."""

    def __init__(
        self,
        db_path: str | Path,
        on_position_closed: Callable[[str, str], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.on_position_closed = on_position_closed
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

                CREATE TABLE IF NOT EXISTS strategy_wallets (
                    strategy_id TEXT PRIMARY KEY,
                    strategy_type TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    allocated_budget REAL NOT NULL,
                    available_cash REAL NOT NULL,
                    reserved_cash REAL NOT NULL DEFAULT 0.0,
                    realized_pl REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT NOT NULL,
                    target_pct REAL
                );

                CREATE TABLE IF NOT EXISTS strategy_positions (
                    strategy_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    qty REAL NOT NULL DEFAULT 0.0,
                    avg_entry_price REAL NOT NULL DEFAULT 0.0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (strategy_id, symbol)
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
                    strategy_id TEXT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty REAL NOT NULL,
                    type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reserved_amount REAL NOT NULL DEFAULT 0.0,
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

                CREATE TABLE IF NOT EXISTS bars_history (
                    symbol TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume INTEGER NOT NULL,
                    source TEXT NOT NULL DEFAULT 'live',
                    PRIMARY KEY (symbol, timestamp)
                );

                CREATE INDEX IF NOT EXISTS idx_bars_history_symbol_ts ON bars_history(symbol, timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_orders_submitted ON orders(submitted_at DESC);
                CREATE INDEX IF NOT EXISTS idx_events_timestamp ON events(id DESC);
                """
            )
            for alter_sql in (
                "ALTER TABLE orders ADD COLUMN strategy_id TEXT",
                "ALTER TABLE orders ADD COLUMN reserved_amount REAL NOT NULL DEFAULT 0.0",
                "ALTER TABLE strategy_wallets ADD COLUMN target_pct REAL",
            ):
                try:
                    conn.execute(alter_sql)
                except sqlite3.OperationalError:
                    pass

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

    def sync_strategy_wallet(
        self,
        strategy_id: str,
        strategy_type: str,
        allocated_budget: float,
        target_pct: float | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        """Legt ein Strategie-Wallet an oder passt das Budget bei Config-Änderung an."""
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO strategy_wallets (
                        strategy_id, strategy_type, enabled, allocated_budget,
                        available_cash, reserved_cash, realized_pl, updated_at, target_pct
                    )
                    VALUES (?, ?, ?, ?, ?, 0.0, 0.0, ?, ?)
                    """,
                    (
                        strategy_id,
                        strategy_type,
                        1 if enabled else 0,
                        allocated_budget,
                        allocated_budget,
                        now,
                        target_pct,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE strategy_wallets
                    SET strategy_type = ?,
                        target_pct = COALESCE(?, target_pct),
                        updated_at = ?
                    WHERE strategy_id = ?
                    """,
                    (strategy_type, target_pct, now, strategy_id),
                )

            row = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            assert row is not None
            return dict(row)

    def set_strategy_budget(self, strategy_id: str, new_budget: float) -> dict[str, Any]:
        """Passt das Dollar-Budget einer bestehenden Strategie live an."""
        if new_budget <= 0:
            raise ValueError("Budget muss größer als 0 sein.")
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            if existing is None:
                raise KeyError(f"Unbekannte Strategie-ID: '{strategy_id}'")

            delta = new_budget - float(existing["allocated_budget"])
            new_available = max(0.0, float(existing["available_cash"]) + delta)
            conn.execute(
                """
                UPDATE strategy_wallets
                SET allocated_budget = ?, available_cash = ?, updated_at = ?
                WHERE strategy_id = ?
                """,
                (new_budget, new_available, now, strategy_id),
            )
            row = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            assert row is not None
            return dict(row)

    def set_strategy_enabled(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            if existing is None:
                raise KeyError(f"Unbekannte Strategie-ID: '{strategy_id}'")

            conn.execute(
                """
                UPDATE strategy_wallets
                SET enabled = ?, updated_at = ?
                WHERE strategy_id = ?
                """,
                (1 if enabled else 0, now, strategy_id),
            )
            row = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            assert row is not None
            return dict(row)

    def get_recent_signals(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM signals ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
     
    def apply_rebalanced_budgets(self, allocations: list[dict[str, Any]]) -> None:
        """Schreibt die neu berechneten Ziel-Budgets und freien Kassen atomar in SQLite."""
        now = _utc_now_iso()
        with self._connect() as conn:
            for item in allocations:
                conn.execute(
                    """
                    UPDATE strategy_wallets
                    SET allocated_budget = ?,
                        available_cash = ?,
                        target_pct = COALESCE(?, target_pct),
                        updated_at = ?
                    WHERE strategy_id = ?
                    """,
                    (
                        item["allocated_budget"],
                        item["available_cash"],
                        item.get("target_pct"),
                        now,
                        item["strategy_id"],
                    ),
                )

    def get_strategy_wallet(self, strategy_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_all_strategy_wallets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM strategy_wallets ORDER BY strategy_id ASC").fetchall()
            return [dict(r) for r in rows]

    def get_strategy_position(self, strategy_id: str, symbol: str) -> dict[str, Any]:
        clean_symbol = symbol.upper()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM strategy_positions WHERE strategy_id = ? AND symbol = ?",
                (strategy_id, clean_symbol),
            ).fetchone()
            if row is None:
                return {
                    "strategy_id": strategy_id,
                    "symbol": clean_symbol,
                    "qty": 0.0,
                    "avg_entry_price": 0.0,
                }
            return dict(row)

    def get_all_strategy_positions(self, strategy_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if strategy_id:
                rows = conn.execute(
                    "SELECT * FROM strategy_positions WHERE strategy_id = ? AND qty > 0 ORDER BY symbol ASC",
                    (strategy_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM strategy_positions WHERE qty > 0 ORDER BY strategy_id ASC, symbol ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def reserve_cash_for_order(self, strategy_id: str, amount: float) -> None:
        if amount <= 0:
            return
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT available_cash, reserved_cash FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            if row is None:
                return
            available = float(row["available_cash"])
            if available < amount:
                raise ValueError(
                    f"Nicht genügend Budget in '{strategy_id}': verfügbar {available:.2f} $, benötigt {amount:.2f} $"
                )
            conn.execute(
                """
                UPDATE strategy_wallets
                SET available_cash = ?, reserved_cash = ?, updated_at = ?
                WHERE strategy_id = ?
                """,
                (available - amount, float(row["reserved_cash"]) + amount, now, strategy_id),
            )

    def release_reserved_cash(self, strategy_id: str, amount: float) -> None:
        if amount <= 0:
            return
        now = _utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT available_cash, reserved_cash FROM strategy_wallets WHERE strategy_id = ?",
                (strategy_id,),
            ).fetchone()
            if row is None:
                return
            reserved = float(row["reserved_cash"])
            release = min(reserved, amount)
            conn.execute(
                """
                UPDATE strategy_wallets
                SET available_cash = ?, reserved_cash = ?, updated_at = ?
                WHERE strategy_id = ?
                """,
                (float(row["available_cash"]) + release, reserved - release, now, strategy_id),
            )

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

    def upsert_order(
        self,
        order: Order,
        strategy_id: str | None = None,
        reserved_amount: float = 0.0,
    ) -> None:
        now = _utc_now_iso()
        resolved_strategy_id = strategy_id or extract_strategy_id_from_client_order_id(order.client_order_id)
        closed_symbol: str | None = None
        effective_strategy_id: str | None = None

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT status, strategy_id, reserved_amount FROM orders WHERE id = ?",
                (order.id,),
            ).fetchone()

            prev_status = existing["status"] if existing else None
            effective_strategy_id = resolved_strategy_id or (existing["strategy_id"] if existing else None)
            effective_reserved = reserved_amount if reserved_amount > 0 else (
                float(existing["reserved_amount"]) if existing else 0.0
            )

            conn.execute(
                """
                INSERT INTO orders (
                    id, client_order_id, strategy_id, symbol, side, qty, type, status,
                    reserved_amount, submitted_at, filled_at, filled_avg_price, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    strategy_id = COALESCE(excluded.strategy_id, orders.strategy_id),
                    status = excluded.status,
                    filled_at = COALESCE(excluded.filled_at, orders.filled_at),
                    filled_avg_price = COALESCE(excluded.filled_avg_price, orders.filled_avg_price),
                    updated_at = excluded.updated_at
                """,
                (
                    order.id,
                    order.client_order_id,
                    effective_strategy_id,
                    order.symbol,
                    order.side,
                    order.qty,
                    order.type,
                    order.status,
                    effective_reserved,
                    order.submitted_at.isoformat(),
                    order.filled_at.isoformat() if order.filled_at else None,
                    order.filled_avg_price,
                    now,
                ),
            )

            if effective_strategy_id and prev_status != order.status:
                closed_symbol = self._apply_order_status_to_wallet(
                    conn=conn,
                    strategy_id=effective_strategy_id,
                    order=order,
                    reserved_amount=effective_reserved,
                    now=now,
                )

        if closed_symbol and effective_strategy_id and self.on_position_closed is not None:
            self.on_position_closed(effective_strategy_id, closed_symbol)

    def _apply_order_status_to_wallet(
        self,
        conn: sqlite3.Connection,
        strategy_id: str,
        order: Order,
        reserved_amount: float,
        now: str,
    ) -> str | None:
        wallet = conn.execute(
            "SELECT * FROM strategy_wallets WHERE strategy_id = ?",
            (strategy_id,),
        ).fetchone()
        if wallet is None:
            return None

        status = order.status.lower()
        side = order.side.lower()

        if status == "filled" and order.filled_avg_price is not None:
            fill_price = float(order.filled_avg_price)
            fill_qty = float(order.qty)

            if side == "buy":
                actual_cost = fill_qty * fill_price
                reserved_now = float(wallet["reserved_cash"])
                release = min(reserved_now, reserved_amount)
                new_available = max(0.0, float(wallet["available_cash"]) + release - actual_cost)
                new_reserved = max(0.0, reserved_now - release)
                conn.execute(
                    """
                    UPDATE strategy_wallets
                    SET available_cash = ?, reserved_cash = ?, updated_at = ?
                    WHERE strategy_id = ?
                    """,
                    (new_available, new_reserved, now, strategy_id),
                )
                conn.execute(
                    "UPDATE orders SET reserved_amount = 0.0 WHERE id = ?",
                    (order.id,),
                )

                pos = conn.execute(
                    "SELECT qty, avg_entry_price FROM strategy_positions WHERE strategy_id = ? AND symbol = ?",
                    (strategy_id, order.symbol),
                ).fetchone()
                old_qty = float(pos["qty"]) if pos else 0.0
                old_avg = float(pos["avg_entry_price"]) if pos else 0.0
                total_qty = old_qty + fill_qty
                new_avg = ((old_qty * old_avg) + (fill_qty * fill_price)) / total_qty if total_qty > 0 else 0.0

                conn.execute(
                    """
                    INSERT INTO strategy_positions (strategy_id, symbol, qty, avg_entry_price, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(strategy_id, symbol) DO UPDATE SET
                        qty = excluded.qty,
                        avg_entry_price = excluded.avg_entry_price,
                        updated_at = excluded.updated_at
                    """,
                    (strategy_id, order.symbol, total_qty, new_avg, now),
                )
                return None

            elif side == "sell":
                proceeds = fill_qty * fill_price
                pos = conn.execute(
                    "SELECT qty, avg_entry_price FROM strategy_positions WHERE strategy_id = ? AND symbol = ?",
                    (strategy_id, order.symbol),
                ).fetchone()
                old_qty = float(pos["qty"]) if pos else 0.0
                old_avg = float(pos["avg_entry_price"]) if pos else fill_price
                sold_qty = min(old_qty, fill_qty) if old_qty > 0 else fill_qty
                trade_pl = (fill_price - old_avg) * sold_qty

                new_available = float(wallet["available_cash"]) + proceeds
                new_realized_pl = float(wallet["realized_pl"]) + trade_pl
                conn.execute(
                    """
                    UPDATE strategy_wallets
                    SET available_cash = ?, realized_pl = ?, updated_at = ?
                    WHERE strategy_id = ?
                    """,
                    (new_available, new_realized_pl, now, strategy_id),
                )

                remaining_qty = max(0.0, old_qty - fill_qty)
                new_avg = old_avg if remaining_qty > 0 else 0.0
                conn.execute(
                    """
                    INSERT INTO strategy_positions (strategy_id, symbol, qty, avg_entry_price, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(strategy_id, symbol) DO UPDATE SET
                        qty = excluded.qty,
                        avg_entry_price = excluded.avg_entry_price,
                        updated_at = excluded.updated_at
                    """,
                    (strategy_id, order.symbol, remaining_qty, new_avg, now),
                )
                if old_qty > 0 and remaining_qty == 0.0:
                    return order.symbol
                return None

        elif status in ("canceled", "expired", "rejected") and side == "buy" and reserved_amount > 0:
            reserved_now = float(wallet["reserved_cash"])
            release = min(reserved_now, reserved_amount)
            conn.execute(
                """
                UPDATE strategy_wallets
                SET available_cash = ?, reserved_cash = ?, updated_at = ?
                WHERE strategy_id = ?
                """,
                (float(wallet["available_cash"]) + release, reserved_now - release, now, strategy_id),
            )
            conn.execute("UPDATE orders SET reserved_amount = 0.0 WHERE id = ?", (order.id,))

        return None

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

    def save_bar(self, bar: Bar, source: str = "live") -> None:
        """Speichert eine einzelne Minutenkerze (idempotent nach Symbol + UTC-Zeitstempel)."""
        self.save_bars([bar], source=source)

    def save_bars(self, bars: Sequence[Bar], source: str = "historical") -> int:
        """Speichert mehrere Minutenkerzen atomar in bars_history."""
        rows = [
            (
                b.symbol.upper(),
                b.timestamp.astimezone(timezone.utc).isoformat(),
                float(b.open),
                float(b.high),
                float(b.low),
                float(b.close),
                int(b.volume),
                source,
            )
            for b in bars
        ]
        if not rows:
            return 0

        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO bars_history (symbol, timestamp, open, high, low, close, volume, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timestamp) DO UPDATE SET
                    open = excluded.open,
                    high = excluded.high,
                    low = excluded.low,
                    close = excluded.close,
                    volume = excluded.volume,
                    source = CASE
                        WHEN bars_history.source = 'live' THEN 'live'
                        ELSE excluded.source
                    END
                """,
                rows,
            )
        return len(rows)

    def get_recent_bars(self, symbol: str, limit: int = 200) -> list[Bar]:
        """Liefert die letzten N Kerzen eines Symbols in chronologischer Reihenfolge (alt -> neu)."""
        clean_symbol = symbol.strip().upper()
        if limit <= 0:
            return []

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT symbol, timestamp, open, high, low, close, volume
                FROM bars_history
                WHERE symbol = ?
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (clean_symbol, limit),
            ).fetchall()

        bars = [
            Bar(
                symbol=str(r["symbol"]),
                timestamp=datetime.fromisoformat(str(r["timestamp"])),
                open=float(r["open"]),
                high=float(r["high"]),
                low=float(r["low"]),
                close=float(r["close"]),
                volume=int(r["volume"]),
            )
            for r in reversed(rows)
        ]
        return bars

    def get_bars_stats(self) -> list[dict[str, Any]]:
        """Gibt pro Symbol die Anzahl gespeicherter Kerzen sowie den Zeitraum zurück."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    symbol,
                    COUNT(*) AS count,
                    MIN(timestamp) AS first_timestamp,
                    MAX(timestamp) AS last_timestamp
                FROM bars_history
                GROUP BY symbol
                ORDER BY symbol ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]