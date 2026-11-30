"""SQLite storage for wallets, settings, alert dedup and monitor state.

All writes are tiny, so plain ``sqlite3`` from the event loop is fine.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any

from .config import Config

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (
    address  TEXT PRIMARY KEY,
    label    TEXT NOT NULL,
    added_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sent_alerts (
    key     TEXT PRIMARY KEY,
    sent_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# name -> (type, description)
SETTINGS: dict[str, tuple[type, str]] = {
    "fills": (bool, "Alert when an order is completely filled"),
    "partial_fills": (bool, "Also alert on every partial fill as it happens"),
    "orders": (bool, "Alert on TP/SL triggers, cancels and rejects"),
    "liq": (bool, "Liquidation distance warnings"),
    "pnl": (bool, "Unrealized PnL threshold alerts"),
    "funding": (bool, "Alert on every funding payment (the summaries always include funding)"),
    "liq_pct": (float, "Warn when price is within X% of liquidation"),
    "pnl_usd": (float, "Alert each time uPnL crosses a multiple of $X (0 = off)"),
    "pnl_pct": (float, "Alert each time ROE crosses a multiple of X% (0 = off)"),
    "funding_min": (float, "Only alert funding payments of at least $X"),
    "summary": (str, "Daily summary time HH:MM, or 'off'"),
    "weekly": (str, "Weekly summary day and time, e.g. 'mon 08:00', or 'off'"),
}


class Database:
    def __init__(self, path: str, config: Config):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self.defaults: dict[str, Any] = {
            "fills": True,
            "partial_fills": False,
            "orders": False,
            "liq": True,
            "pnl": False,
            "funding": False,
            "liq_pct": config.liq_warn_pct,
            "pnl_usd": config.pnl_step_usd,
            "pnl_pct": config.pnl_step_pct,
            "funding_min": config.funding_min_usd,
            "summary": config.daily_summary_time,
            "weekly": config.weekly_summary,
        }
        # Wallets from the environment are always present.
        for address, label in config.wallets:
            self.conn.execute(
                "INSERT OR IGNORE INTO wallets(address, label, added_at) VALUES (?, ?, ?)",
                (address, label, int(time.time())),
            )
        self.conn.commit()

    # -- wallets ---------------------------------------------------------
    def wallets(self) -> list[tuple[str, str]]:
        rows = self.conn.execute("SELECT address, label FROM wallets ORDER BY added_at, label")
        return [(r["address"], r["label"]) for r in rows]

    def add_wallet(self, address: str, label: str) -> bool:
        cur = self.conn.execute(
            "INSERT OR REPLACE INTO wallets(address, label, added_at) VALUES (?, ?, "
            "COALESCE((SELECT added_at FROM wallets WHERE address = ?), ?))",
            (address.lower(), label, address.lower(), int(time.time())),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def remove_wallet(self, address_or_label: str) -> str | None:
        key = address_or_label.strip()
        row = self.conn.execute(
            "SELECT address FROM wallets WHERE address = ? OR label = ?", (key.lower(), key)
        ).fetchone()
        if not row:
            return None
        self.conn.execute("DELETE FROM wallets WHERE address = ?", (row["address"],))
        self.conn.execute("DELETE FROM state WHERE key LIKE ?", (f"%:{row['address']}:%",))
        self.conn.commit()
        return row["address"]

    def label(self, address: str) -> str:
        row = self.conn.execute(
            "SELECT label FROM wallets WHERE address = ?", (address.lower(),)
        ).fetchone()
        return row["label"] if row else address[:6] + "…" + address[-4:]

    # -- settings --------------------------------------------------------
    def get(self, name: str) -> Any:
        typ, _ = SETTINGS[name]
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (name,)).fetchone()
        if row is None:
            return self.defaults[name]
        raw = row["value"]
        if typ is bool:
            return raw == "1"
        if typ is float:
            return float(raw)
        return raw

    def set(self, name: str, value: Any) -> None:
        typ, _ = SETTINGS[name]
        if typ is bool:
            stored = "1" if value else "0"
        else:
            stored = str(value)
        self.conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (name, stored))
        self.conn.commit()

    def all_settings(self) -> dict[str, Any]:
        return {name: self.get(name) for name in SETTINGS}

    # -- dedup -----------------------------------------------------------
    def mark_sent(self, key: str) -> bool:
        """Record an alert key. Returns False if it was already sent."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO sent_alerts(key, sent_at) VALUES (?, ?)", (key, int(time.time()))
        )
        self.conn.commit()
        return cur.rowcount == 1

    def prune_sent(self, max_age_days: int = 14) -> int:
        cutoff = int(time.time()) - max_age_days * 86400
        cur = self.conn.execute("DELETE FROM sent_alerts WHERE sent_at < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount

    # -- monitor state ---------------------------------------------------
    def get_state(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_state(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO state(key, value) VALUES (?, ?)", (key, json.dumps(value))
        )
        self.conn.commit()

    def delete_state(self, key: str) -> None:
        self.conn.execute("DELETE FROM state WHERE key = ?", (key,))
        self.conn.commit()

    def state_keys(self, prefix: str) -> list[str]:
        rows = self.conn.execute("SELECT key FROM state WHERE key LIKE ?", (prefix + "%",))
        return [r["key"] for r in rows]
