"""Configuration loaded from environment variables (or a .env file)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")

MAINNET_API = "https://api.hyperliquid.xyz"
TESTNET_API = "https://api.hyperliquid-testnet.xyz"
MAINNET_WS = "wss://api.hyperliquid.xyz/ws"
TESTNET_WS = "wss://api.hyperliquid-testnet.xyz/ws"


class ConfigError(ValueError):
    pass


def is_address(value: str) -> bool:
    return bool(ADDRESS_RE.match(value.strip()))


def parse_wallets(raw: str) -> list[tuple[str, str]]:
    """Parse ``label=0xabc,0xdef`` into ``[(address, label), ...]``.

    Rejects anything that looks like a private key (64 hex chars) so it can
    never end up in logs or the database by accident.
    """
    wallets: list[tuple[str, str]] = []
    for i, part in enumerate(p.strip() for p in raw.split(",")):
        if not part:
            continue
        label, _, addr = part.rpartition("=")
        addr = addr.strip()
        label = label.strip() or f"wallet{i + 1}"
        if re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", addr):
            raise ConfigError(
                "HL_WALLETS contains what looks like a PRIVATE KEY. "
                "Only use public wallet addresses (0x + 40 hex characters)."
            )
        if not is_address(addr):
            raise ConfigError(f"Invalid wallet address in HL_WALLETS: {addr!r}")
        wallets.append((addr.lower(), label))
    return wallets


def parse_hhmm(value: str) -> time | None:
    value = value.strip().lower()
    if value in ("", "off", "none", "disabled"):
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ConfigError(f"Invalid time {value!r}, expected HH:MM or 'off'")
    return time(int(m.group(1)), int(m.group(2)))


WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_weekly(value: str) -> tuple[int, time] | None:
    """Parse 'mon 08:00' into (weekday, time) with Monday = 0, or None for 'off'."""
    value = value.strip().lower()
    if value in ("", "off", "none", "disabled"):
        return None
    parts = value.split()
    if len(parts) != 2 or parts[0][:3] not in WEEKDAYS:
        raise ConfigError(f"Invalid weekly time {value!r}, expected e.g. 'mon 08:00' or 'off'")
    at = parse_hhmm(parts[1])
    if at is None:
        raise ConfigError(f"Invalid weekly time {value!r}")
    return WEEKDAYS.index(parts[0][:3]), at


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


@dataclass
class Config:
    bot_token: str
    chat_id: int
    wallets: list[tuple[str, str]]
    testnet: bool = False
    db_path: str = "./data/bot.db"
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))
    liq_warn_pct: float = 10.0
    pnl_step_usd: float = 500.0
    pnl_step_pct: float = 10.0
    funding_min_usd: float = 1.0
    daily_summary_time: str = "08:00"
    weekly_summary: str = "mon 08:00"
    kinetiq_digest: str = "mon 09:00"
    kinetiq_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))
    lighter_digest: str = "mon 09:00"
    lighter_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))
    lighter_alert_hours: float = 3.0
    pump_digest: str = "mon 09:00"
    pump_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))
    pump_alert_hours: float = 3.0
    venice_digest: str = "mon 09:00"
    venice_tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Amsterdam"))
    venice_alert_hours: float = 3.0
    monitor_interval: float = 30.0
    log_level: str = "INFO"

    @property
    def api_url(self) -> str:
        return TESTNET_API if self.testnet else MAINNET_API

    @property
    def ws_url(self) -> str:
        return TESTNET_WS if self.testnet else MAINNET_WS

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        if not token or "replace-me" in token:
            raise ConfigError("TELEGRAM_BOT_TOKEN is not set (get one from @BotFather)")
        chat_raw = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        try:
            chat_id = int(chat_raw)
        except ValueError as exc:
            raise ConfigError("TELEGRAM_CHAT_ID must be your numeric Telegram chat ID") from exc

        tz_name = os.getenv("TIMEZONE", "UTC").strip() or "UTC"
        summary = os.getenv("DAILY_SUMMARY_TIME", "08:00").strip() or "off"
        weekly = os.getenv("WEEKLY_SUMMARY", "mon 08:00").strip() or "off"
        parse_weekly(weekly)
        kinetiq = os.getenv("KINETIQ_DIGEST", "mon 09:00").strip() or "off"
        parse_weekly(kinetiq)
        kinetiq_tz = os.getenv("KINETIQ_DIGEST_TZ", "Europe/Amsterdam").strip() or "Europe/Amsterdam"
        lighter = os.getenv("LIGHTER_DIGEST", "mon 09:00").strip() or "off"
        parse_weekly(lighter)
        lighter_tz = os.getenv("LIGHTER_DIGEST_TZ", "Europe/Amsterdam").strip() or "Europe/Amsterdam"
        pump = os.getenv("PUMP_DIGEST", "mon 09:00").strip() or "off"
        parse_weekly(pump)
        pump_tz = os.getenv("PUMP_DIGEST_TZ", "Europe/Amsterdam").strip() or "Europe/Amsterdam"
        venice = os.getenv("VENICE_DIGEST", "mon 09:00").strip() or "off"
        parse_weekly(venice)
        venice_tz = os.getenv("VENICE_DIGEST_TZ", "Europe/Amsterdam").strip() or "Europe/Amsterdam"
        parse_hhmm(summary)  # validate early

        return cls(
            bot_token=token,
            chat_id=chat_id,
            wallets=parse_wallets(os.getenv("HL_WALLETS", "")),
            testnet=os.getenv("HL_TESTNET", "false").strip().lower() in ("1", "true", "yes"),
            db_path=os.getenv("DB_PATH", "./data/bot.db").strip(),
            timezone=ZoneInfo(tz_name),
            liq_warn_pct=_float("LIQ_WARN_PCT", 10.0),
            pnl_step_usd=_float("PNL_STEP_USD", 500.0),
            pnl_step_pct=_float("PNL_STEP_PCT", 10.0),
            funding_min_usd=_float("FUNDING_MIN_USD", 1.0),
            daily_summary_time=summary,
            weekly_summary=weekly,
            kinetiq_digest=kinetiq,
            kinetiq_tz=ZoneInfo(kinetiq_tz),
            lighter_digest=lighter,
            lighter_tz=ZoneInfo(lighter_tz),
            lighter_alert_hours=max(0.0, _float("LIGHTER_ALERT_HOURS", 3.0)),
            pump_digest=pump,
            pump_tz=ZoneInfo(pump_tz),
            pump_alert_hours=max(0.0, _float("PUMP_ALERT_HOURS", 3.0)),
            venice_digest=venice,
            venice_tz=ZoneInfo(venice_tz),
            venice_alert_hours=max(0.0, _float("VENICE_ALERT_HOURS", 3.0)),
            monitor_interval=max(5.0, _float("MONITOR_INTERVAL", 30.0)),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        )
