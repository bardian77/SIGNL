"""SQLite database manager for the signl Kalshi trading bot.

Stores watchlist, positions, trade log, and price alerts. All public functions
return either a structured result (dict/list) or, on error, a string starting
with ``"ERROR:"`` so that the Telegram-facing layer can relay the message
without raising.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

DB_PATH = os.environ.get(
    "SIGNL_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "signl.db"),
)

_VALID_MODES = {"auto", "manual"}
_VALID_SIDES = {"yes", "no"}
_VALID_ACTIONS = {"buy", "sell"}
_VALID_ALERTS = {"price_above", "price_below"}


def _utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string with a Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with foreign keys and Row factory enabled."""
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> str:
    """Create all tables if they do not yet exist.

    Idempotent. Returns ``"ok"`` on success or an ``"ERROR: ..."`` string.
    """
    try:
        with _connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watchlist (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker       TEXT    NOT NULL UNIQUE,
                    mode         TEXT    NOT NULL CHECK (mode IN ('auto','manual')),
                    added_at     TEXT    NOT NULL,
                    last_checked TEXT,
                    is_active    INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS positions (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker        TEXT    NOT NULL,
                    side          TEXT    NOT NULL CHECK (side IN ('yes','no')),
                    num_contracts INTEGER NOT NULL,
                    entry_price   INTEGER NOT NULL,
                    current_price INTEGER,
                    status        TEXT    NOT NULL CHECK (status IN ('open','closed')),
                    opened_at     TEXT    NOT NULL,
                    closed_at     TEXT,
                    pnl           INTEGER
                );

                CREATE TABLE IF NOT EXISTS trade_log (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker          TEXT    NOT NULL,
                    action          TEXT    NOT NULL CHECK (action IN ('buy','sell')),
                    side            TEXT    NOT NULL CHECK (side IN ('yes','no')),
                    contracts       INTEGER NOT NULL,
                    price           INTEGER NOT NULL,
                    reason          TEXT,
                    sentiment_score REAL,
                    confidence      TEXT,
                    timestamp       TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS alerts (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker     TEXT    NOT NULL,
                    alert_type TEXT    NOT NULL CHECK (alert_type IN ('price_above','price_below')),
                    threshold  INTEGER NOT NULL,
                    triggered  INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT    NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_watchlist_active ON watchlist(is_active);
                CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);
                CREATE INDEX IF NOT EXISTS idx_positions_ticker ON positions(ticker);
                CREATE INDEX IF NOT EXISTS idx_trade_log_ticker ON trade_log(ticker);
                CREATE INDEX IF NOT EXISTS idx_alerts_triggered ON alerts(triggered);
                """
            )
        return "ok"
    except Exception as exc:
        return f"ERROR: init_db failed: {exc}"


def add_to_watchlist(ticker: str, mode: str) -> str:
    """Add a market to the watchlist.

    Reactivates and updates the row if the ticker was previously soft-deleted.
    Returns a human-readable status string.
    """
    ticker = (ticker or "").strip().upper()
    mode = (mode or "").strip().lower()
    if not ticker:
        return "ERROR: ticker is required"
    if mode not in _VALID_MODES:
        return f"ERROR: mode must be one of {sorted(_VALID_MODES)}"
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, is_active, mode FROM watchlist WHERE ticker = ?", (ticker,)
            )
            row = cur.fetchone()
            now = _utcnow_iso()
            if row is None:
                conn.execute(
                    "INSERT INTO watchlist (ticker, mode, added_at, is_active) "
                    "VALUES (?, ?, ?, 1)",
                    (ticker, mode, now),
                )
                return f"added {ticker} in {mode} mode"
            if row["is_active"] == 1:
                if row["mode"] == mode:
                    return f"{ticker} is already on the watchlist in {mode} mode"
                conn.execute(
                    "UPDATE watchlist SET mode = ? WHERE id = ?", (mode, row["id"])
                )
                return f"{ticker} was already on the watchlist; mode updated to {mode}"
            conn.execute(
                "UPDATE watchlist SET is_active = 1, mode = ?, added_at = ? WHERE id = ?",
                (mode, now, row["id"]),
            )
            return f"re-activated {ticker} in {mode} mode"
    except Exception as exc:
        return f"ERROR: add_to_watchlist failed: {exc}"


def remove_from_watchlist(ticker: str) -> str:
    """Soft-delete a market from the watchlist."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return "ERROR: ticker is required"
    try:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE watchlist SET is_active = 0 WHERE ticker = ? AND is_active = 1",
                (ticker,),
            )
            if cur.rowcount == 0:
                return f"{ticker} is not on the active watchlist"
            return f"removed {ticker} from the watchlist"
    except Exception as exc:
        return f"ERROR: remove_from_watchlist failed: {exc}"


def get_watchlist() -> list[dict[str, Any]] | str:
    """Return every active watchlist row as a list of dicts."""
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, mode, added_at, last_checked, is_active "
                "FROM watchlist WHERE is_active = 1 ORDER BY ticker"
            )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_watchlist failed: {exc}"


def update_mode(ticker: str, mode: str) -> str:
    """Switch a watchlist entry between ``auto`` and ``manual`` modes."""
    ticker = (ticker or "").strip().upper()
    mode = (mode or "").strip().lower()
    if not ticker:
        return "ERROR: ticker is required"
    if mode not in _VALID_MODES:
        return f"ERROR: mode must be one of {sorted(_VALID_MODES)}"
    try:
        with _connect() as conn:
            cur = conn.execute(
                "UPDATE watchlist SET mode = ? WHERE ticker = ? AND is_active = 1",
                (mode, ticker),
            )
            if cur.rowcount == 0:
                return f"{ticker} is not on the active watchlist"
            return f"{ticker} mode set to {mode}"
    except Exception as exc:
        return f"ERROR: update_mode failed: {exc}"


def update_last_checked(ticker: str) -> str:
    """Stamp ``last_checked`` on a watchlist row to the current UTC time."""
    ticker = (ticker or "").strip().upper()
    try:
        with _connect() as conn:
            conn.execute(
                "UPDATE watchlist SET last_checked = ? WHERE ticker = ?",
                (_utcnow_iso(), ticker),
            )
        return "ok"
    except Exception as exc:
        return f"ERROR: update_last_checked failed: {exc}"


def log_trade(
    ticker: str,
    action: str,
    side: str,
    contracts: int,
    price: int,
    reason: str | None = None,
    sentiment_score: float | None = None,
    confidence: str | None = None,
) -> str:
    """Insert one row into ``trade_log``.

    ``price`` is the limit price in cents (0–100). ``sentiment_score`` is the
    Nemotron probability estimate (0–100) when available.
    """
    ticker = (ticker or "").strip().upper()
    action = (action or "").strip().lower()
    side = (side or "").strip().lower()
    if not ticker:
        return "ERROR: ticker is required"
    if action not in _VALID_ACTIONS:
        return f"ERROR: action must be one of {sorted(_VALID_ACTIONS)}"
    if side not in _VALID_SIDES:
        return f"ERROR: side must be one of {sorted(_VALID_SIDES)}"
    try:
        contracts = int(contracts)
        price = int(price)
    except (TypeError, ValueError):
        return "ERROR: contracts and price must be integers"
    if contracts <= 0:
        return "ERROR: contracts must be a positive integer"
    if not 0 <= price <= 100:
        return "ERROR: price must be between 0 and 100 cents"
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO trade_log "
                "(ticker, action, side, contracts, price, reason, "
                " sentiment_score, confidence, timestamp) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ticker,
                    action,
                    side,
                    contracts,
                    price,
                    reason,
                    sentiment_score,
                    confidence,
                    _utcnow_iso(),
                ),
            )
        return "logged"
    except Exception as exc:
        return f"ERROR: log_trade failed: {exc}"


def upsert_position(
    ticker: str,
    side: str,
    num_contracts: int,
    entry_price: int,
    current_price: int | None = None,
) -> str:
    """Insert or update an open position for ``ticker``.

    If an open position already exists for the same (ticker, side), the new
    fill is averaged into the existing entry price and contract count.
    """
    ticker = (ticker or "").strip().upper()
    side = (side or "").strip().lower()
    if side not in _VALID_SIDES:
        return f"ERROR: side must be one of {sorted(_VALID_SIDES)}"
    try:
        num_contracts = int(num_contracts)
        entry_price = int(entry_price)
    except (TypeError, ValueError):
        return "ERROR: num_contracts and entry_price must be integers"
    if num_contracts <= 0:
        return "ERROR: num_contracts must be positive"
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, num_contracts, entry_price FROM positions "
                "WHERE ticker = ? AND side = ? AND status = 'open'",
                (ticker, side),
            )
            row = cur.fetchone()
            now = _utcnow_iso()
            if row is None:
                conn.execute(
                    "INSERT INTO positions "
                    "(ticker, side, num_contracts, entry_price, current_price, "
                    " status, opened_at) "
                    "VALUES (?, ?, ?, ?, ?, 'open', ?)",
                    (ticker, side, num_contracts, entry_price, current_price, now),
                )
                return "position opened"
            total_contracts = row["num_contracts"] + num_contracts
            blended = round(
                (row["num_contracts"] * row["entry_price"] + num_contracts * entry_price)
                / total_contracts
            )
            conn.execute(
                "UPDATE positions SET num_contracts = ?, entry_price = ?, "
                "current_price = COALESCE(?, current_price) WHERE id = ?",
                (total_contracts, blended, current_price, row["id"]),
            )
        return "position updated"
    except Exception as exc:
        return f"ERROR: upsert_position failed: {exc}"


def close_position(ticker: str, side: str, exit_price: int) -> str:
    """Mark the open position for (ticker, side) as closed and record PnL."""
    ticker = (ticker or "").strip().upper()
    side = (side or "").strip().lower()
    if side not in _VALID_SIDES:
        return f"ERROR: side must be one of {sorted(_VALID_SIDES)}"
    try:
        exit_price = int(exit_price)
    except (TypeError, ValueError):
        return "ERROR: exit_price must be an integer"
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, num_contracts, entry_price FROM positions "
                "WHERE ticker = ? AND side = ? AND status = 'open'",
                (ticker, side),
            )
            row = cur.fetchone()
            if row is None:
                return f"no open {side} position for {ticker}"
            pnl = (exit_price - row["entry_price"]) * row["num_contracts"]
            conn.execute(
                "UPDATE positions SET status = 'closed', current_price = ?, "
                "closed_at = ?, pnl = ? WHERE id = ?",
                (exit_price, _utcnow_iso(), pnl, row["id"]),
            )
        return f"position closed, pnl={pnl} cents"
    except Exception as exc:
        return f"ERROR: close_position failed: {exc}"


def update_position_price(ticker: str, current_price: int) -> str:
    """Update ``current_price`` for every open position on ``ticker``."""
    ticker = (ticker or "").strip().upper()
    try:
        current_price = int(current_price)
    except (TypeError, ValueError):
        return "ERROR: current_price must be an integer"
    try:
        with _connect() as conn:
            conn.execute(
                "UPDATE positions SET current_price = ? "
                "WHERE ticker = ? AND status = 'open'",
                (current_price, ticker),
            )
        return "ok"
    except Exception as exc:
        return f"ERROR: update_position_price failed: {exc}"


def get_positions() -> list[dict[str, Any]] | str:
    """Return every open position."""
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, side, num_contracts, entry_price, current_price, "
                " status, opened_at, closed_at, pnl "
                "FROM positions WHERE status = 'open' ORDER BY opened_at DESC"
            )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_positions failed: {exc}"


def get_position(ticker: str) -> dict[str, Any] | None | str:
    """Return the most recent open position for ``ticker`` (or ``None``)."""
    ticker = (ticker or "").strip().upper()
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, side, num_contracts, entry_price, current_price, "
                " status, opened_at, closed_at, pnl "
                "FROM positions WHERE ticker = ? AND status = 'open' "
                "ORDER BY opened_at DESC LIMIT 1",
                (ticker,),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    except Exception as exc:
        return f"ERROR: get_position failed: {exc}"


def add_alert(ticker: str, alert_type: str, threshold: int) -> str:
    """Add a price alert. ``threshold`` is the YES price in cents."""
    ticker = (ticker or "").strip().upper()
    alert_type = (alert_type or "").strip().lower()
    if not ticker:
        return "ERROR: ticker is required"
    if alert_type not in _VALID_ALERTS:
        return f"ERROR: alert_type must be one of {sorted(_VALID_ALERTS)}"
    try:
        threshold = int(threshold)
    except (TypeError, ValueError):
        return "ERROR: threshold must be an integer (cents)"
    if not 0 <= threshold <= 100:
        return "ERROR: threshold must be between 0 and 100 cents"
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO alerts (ticker, alert_type, threshold, created_at) "
                "VALUES (?, ?, ?, ?)",
                (ticker, alert_type, threshold, _utcnow_iso()),
            )
        direction = "above" if alert_type == "price_above" else "below"
        return f"alert set: notify when {ticker} YES is {direction} {threshold}¢"
    except Exception as exc:
        return f"ERROR: add_alert failed: {exc}"


def get_active_alerts(ticker: str | None = None) -> list[dict[str, Any]] | str:
    """Return alerts that have not yet been triggered.

    Optionally filter by ticker.
    """
    try:
        with _connect() as conn:
            if ticker:
                cur = conn.execute(
                    "SELECT id, ticker, alert_type, threshold, triggered, created_at "
                    "FROM alerts WHERE triggered = 0 AND ticker = ?",
                    ((ticker or "").strip().upper(),),
                )
            else:
                cur = conn.execute(
                    "SELECT id, ticker, alert_type, threshold, triggered, created_at "
                    "FROM alerts WHERE triggered = 0"
                )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_active_alerts failed: {exc}"


def evaluate_alerts(ticker: str, current_price: int) -> list[dict[str, Any]] | str:
    """Mark alerts as triggered when ``current_price`` crosses the threshold.

    Returns the list of alerts that fired on this call so callers can notify
    the user once per crossing.
    """
    ticker = (ticker or "").strip().upper()
    try:
        current_price = int(current_price)
    except (TypeError, ValueError):
        return "ERROR: current_price must be an integer"
    fired: list[dict[str, Any]] = []
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, alert_type, threshold, created_at "
                "FROM alerts WHERE triggered = 0 AND ticker = ?",
                (ticker,),
            )
            for row in cur.fetchall():
                hit = (
                    row["alert_type"] == "price_above"
                    and current_price >= row["threshold"]
                ) or (
                    row["alert_type"] == "price_below"
                    and current_price <= row["threshold"]
                )
                if hit:
                    conn.execute(
                        "UPDATE alerts SET triggered = 1 WHERE id = ?", (row["id"],)
                    )
                    fired.append(
                        {
                            "id": row["id"],
                            "ticker": row["ticker"],
                            "alert_type": row["alert_type"],
                            "threshold": row["threshold"],
                            "current_price": current_price,
                            "created_at": row["created_at"],
                        }
                    )
        return fired
    except Exception as exc:
        return f"ERROR: evaluate_alerts failed: {exc}"


def get_triggered_alerts() -> list[dict[str, Any]] | str:
    """Return every alert that has been triggered (history)."""
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, alert_type, threshold, triggered, created_at "
                "FROM alerts WHERE triggered = 1 ORDER BY id DESC"
            )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_triggered_alerts failed: {exc}"


def get_trade_history(ticker: str, limit: int = 50) -> list[dict[str, Any]] | str:
    """Return the most recent trades for ``ticker``."""
    ticker = (ticker or "").strip().upper()
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 50
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, action, side, contracts, price, reason, "
                " sentiment_score, confidence, timestamp "
                "FROM trade_log WHERE ticker = ? ORDER BY id DESC LIMIT ?",
                (ticker, limit),
            )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_trade_history failed: {exc}"


def get_all_trade_history(limit: int = 100) -> list[dict[str, Any]] | str:
    """Return the most recent trades across all tickers."""
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100
    try:
        with _connect() as conn:
            cur = conn.execute(
                "SELECT id, ticker, action, side, contracts, price, reason, "
                " sentiment_score, confidence, timestamp "
                "FROM trade_log ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        return f"ERROR: get_all_trade_history failed: {exc}"


if __name__ == "__main__":
    print(init_db())
