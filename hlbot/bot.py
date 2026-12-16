"""Telegram application: commands, wiring and background services."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from datetime import time as dtime
from html import escape

from telegram import BotCommand, Update
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import fmt, kinetiq, lighter, pump, venice
from .alerts import AlertRouter
from .config import WEEKDAYS, Config, ConfigError, is_address, parse_hhmm, parse_weekly
from .db import SETTINGS, Database
from .hl import HyperliquidClient
from .monitor import Monitor
from .summary import build_summary, total_value
from .ws import StreamManager

log = logging.getLogger(__name__)

TG_LIMIT = 4000

COMMANDS = [
    ("positions", "Open positions with liquidation distance"),
    ("pnl", "Unrealized PnL per position"),
    ("orders", "Open orders, including TP/SL"),
    ("balance", "Account value, margin and spot balances"),
    ("fills", "Recent fills, e.g. /fills 20"),
    ("summary", "Daily summary now; /summary week for the weekly one"),
    ("alerts", "Show or change alert settings"),
    ("wallets", "List watched wallets"),
    ("addwallet", "Watch another address: /addwallet 0x… label"),
    ("removewallet", "Stop watching: /removewallet label"),
    ("status", "Connection status"),
    ("kntq", "Kinetiq weekly digest: KNTQ burns, buybacks, staking, kHYPE, news"),
    ("lighter", "Lighter weekly digest: LIT buybacks, volume, OI, TVL, fees"),
    ("pump", "Pump weekly digest: PUMP buybacks and burns, revenue, volume"),
    ("vvv", "Venice weekly digest: VVV burns, staking, supply"),
    ("help", "Show help"),
]

HELP = """<b>Hyperliquid alert bot</b> (read-only)

<b>Snapshots</b>
/positions · /pnl · /orders · /balance · /fills [n] · /summary [week]
Add a wallet label to any of these to show just that wallet, e.g. <code>/positions main</code>.

<b>Alerts</b> (pushed automatically)
Full fills, liquidation warnings, liquidations, funding payments, and daily and weekly summaries. TP/SL, cancel and PnL alerts can be turned on too.

/alerts shows the settings. Change one with e.g.
<code>/alerts liq_pct 8</code>
<code>/alerts pnl_usd 250</code>
<code>/alerts funding off</code>
<code>/alerts summary 09:30</code>
<code>/alerts weekly sun 20:00</code>

<b>Kinetiq</b>
/kntq · the weekly Kinetiq digest (KNTQ price, burns, buybacks, sKNTQ, kHYPE, news). It is also sent automatically every week.

<b>Lighter</b>
/lighter · the weekly Lighter digest (LIT buybacks, volume, open interest, TVL, fees). Also sent every week, plus alerts when something looks abnormal.

<b>Pump</b>
/pump · the weekly Pump digest (PUMP buybacks and burns, revenue, volume). Also sent every week, plus alerts when something looks abnormal.

<b>Venice</b>
/vvv · the weekly Venice digest (VVV buy-and-burns, emissions, staking, DIEM). Also sent every week, plus alerts on big burns and abnormal moves.

<b>Wallets</b>
/wallets · /addwallet 0x… [label] · /removewallet label
Only public addresses. Never send a private key."""


def split_message(text: str, limit: int = TG_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, current = [], ""
    for block in text.split("\n\n"):
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        while len(block) > limit:
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            chunks.append(block[:cut])
            block = block[cut:].lstrip("\n")
        current = block
    if current:
        chunks.append(current)
    return chunks


class HyperliquidBot:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.db_path, config)
        self.hl = HyperliquidClient(config.api_url)
        self.app: Application = (
            ApplicationBuilder()
            .token(config.bot_token)
            .post_init(self._post_init)
            .post_shutdown(self._post_shutdown)
            .build()
        )
        self.router = AlertRouter(self.db, self.send)
        self.streams = StreamManager(config.ws_url, self.router)
        self.monitor = Monitor(self.db, self.hl, self.router, self.send, config.monitor_interval)
        self.started_at = time.time()
        self._register_handlers()

    # -- sending ---------------------------------------------------------
    async def send(self, text: str) -> None:
        for chunk in split_message(text):
            for attempt in range(3):
                try:
                    await self.app.bot.send_message(
                        self.config.chat_id,
                        chunk,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                    break
                except RetryAfter as exc:
                    delay = exc.retry_after
                    seconds = delay.total_seconds() if hasattr(delay, "total_seconds") else float(delay)
                    await asyncio.sleep(seconds + 1)
                except TelegramError as exc:
                    log.error("Telegram send failed (attempt %d): %s", attempt + 1, exc)
                    await asyncio.sleep(2)

    async def reply(self, update: Update, text: str) -> None:
        for chunk in split_message(text):
            await update.effective_message.reply_text(
                chunk, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )

    # -- lifecycle -------------------------------------------------------
    async def _post_init(self, app: Application) -> None:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
        for address, _ in self.db.wallets():
            self.streams.ensure(address)
        self.monitor.start()
        self.schedule_summary()
        app.job_queue.run_repeating(self._prune_job, interval=86400, first=60, name="prune")
        if self.config.lighter_alert_hours > 0:
            app.job_queue.run_repeating(
                self._lighter_alerts_job,
                interval=self.config.lighter_alert_hours * 3600,
                first=300,
                name="lighter_alerts",
            )
        if self.config.pump_alert_hours > 0:
            app.job_queue.run_repeating(
                self._pump_alerts_job,
                interval=self.config.pump_alert_hours * 3600,
                first=120,
                name="pump_alerts",
            )
        if self.config.venice_alert_hours > 0:
            app.job_queue.run_repeating(
                self._venice_alerts_job,
                interval=self.config.venice_alert_hours * 3600,
                first=180,
                name="venice_alerts",
            )
        wallets = ", ".join(label for _, label in self.db.wallets()) or "none yet, use /addwallet"
        await self.send(f"🤖 Bot started. Watching: {escape(wallets)}")

    async def _post_shutdown(self, app: Application) -> None:
        await self.monitor.stop()
        await self.streams.stop_all()

    def schedule_summary(self) -> None:
        jq = self.app.job_queue
        for job in jq.get_jobs_by_name("daily_summary"):
            job.schedule_removal()
        at = parse_hhmm(self.db.get("summary"))
        if at is not None:
            jq.run_daily(
                self._summary_job,
                time=dtime(at.hour, at.minute, tzinfo=self.config.timezone),
                name="daily_summary",
            )

        for job in jq.get_jobs_by_name("weekly_summary"):
            job.schedule_removal()
        weekly = parse_weekly(self.db.get("weekly"))
        if weekly is not None:
            day, wat = weekly
            jq.run_daily(
                self._weekly_job,
                time=dtime(wat.hour, wat.minute, tzinfo=self.config.timezone),
                days=((day + 1) % 7,),  # PTB counts days from Sunday = 0
                name="weekly_summary",
            )

        for job in jq.get_jobs_by_name("kinetiq_digest"):
            job.schedule_removal()
        kntq = parse_weekly(self.config.kinetiq_digest)
        if kntq is not None:
            day, kat = kntq
            jq.run_daily(
                self._kinetiq_job,
                time=dtime(kat.hour, kat.minute, tzinfo=self.config.kinetiq_tz),
                days=((day + 1) % 7,),  # PTB counts days from Sunday = 0
                name="kinetiq_digest",
            )

        for job in jq.get_jobs_by_name("lighter_digest"):
            job.schedule_removal()
        lt = parse_weekly(self.config.lighter_digest)
        if lt is not None:
            day, lat = lt
            jq.run_daily(
                self._lighter_job,
                time=dtime(lat.hour, lat.minute, tzinfo=self.config.lighter_tz),
                days=((day + 1) % 7,),  # PTB counts days from Sunday = 0
                name="lighter_digest",
            )

        for job in jq.get_jobs_by_name("pump_digest"):
            job.schedule_removal()
        pw = parse_weekly(self.config.pump_digest)
        if pw is not None:
            day, pat = pw
            jq.run_daily(
                self._pump_job,
                time=dtime(pat.hour, pat.minute, tzinfo=self.config.pump_tz),
                days=((day + 1) % 7,),  # PTB counts days from Sunday = 0
                name="pump_digest",
            )

        for job in jq.get_jobs_by_name("venice_digest"):
            job.schedule_removal()
        vw = parse_weekly(self.config.venice_digest)
        if vw is not None:
            day, vat = vw
            jq.run_daily(
                self._venice_job,
                time=dtime(vat.hour, vat.minute, tzinfo=self.config.venice_tz),
                days=((day + 1) % 7,),  # PTB counts days from Sunday = 0
                name="venice_digest",
            )

    async def _pump_digest_text(self) -> str:
        state = self.db.get_state("pump", {}) or {}
        text = await pump.digest(state)
        self.db.set_state("pump", state)
        return text

    async def _pump_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(escape(await self._pump_digest_text()))

    async def _pump_alerts_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        now = datetime.now(timezone.utc)
        try:
            data = await pump.snapshot(now)
        except Exception as exc:  # noqa: BLE001
            log.warning("Pump alert check failed: %s", exc)
            return
        state = self.db.get_state("pump", {}) or {}
        for key, text in pump.check_alerts(data, now, state):
            if self.db.mark_sent(key):
                await self.send(escape(text))
        self.db.set_state("pump", state)

    async def _venice_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(escape(await venice.digest()))

    async def _venice_alerts_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        now = datetime.now(timezone.utc)
        try:
            data = await venice.alert_snapshot(now)
        except Exception as exc:  # noqa: BLE001
            log.warning("Venice alert check failed: %s", exc)
            return
        state = self.db.get_state("venice", {}) or {}
        for key, text in venice.check_alerts(data, now, state):
            if self.db.mark_sent(key):
                await self.send(escape(text))
        self.db.set_state("venice", state)

    async def _lighter_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(escape(await lighter.digest()))

    async def _lighter_alerts_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        now = datetime.now(timezone.utc)
        try:
            data = await lighter.snapshot(now, buyback_days=2)
        except Exception as exc:  # noqa: BLE001
            log.warning("Lighter alert check failed: %s", exc)
            return
        state = self.db.get_state("lighter", {}) or {}
        for key, text in lighter.check_alerts(data, now, state):
            if self.db.mark_sent(key):
                await self.send(escape(text))
        self.db.set_state("lighter", state)

    async def _kinetiq_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(escape(await kinetiq.digest()))

    async def _summary_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(await build_summary(self.db, self.hl, update_baseline=True))

    async def _weekly_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.send(await build_summary(self.db, self.hl, update_baseline=True, weekly=True))

    async def _prune_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        removed = self.db.prune_sent()
        log.info("Pruned %d old alert keys", removed)

    # -- handlers --------------------------------------------------------
    def _register_handlers(self) -> None:
        allowed = filters.Chat(chat_id=self.config.chat_id)
        handlers = {
            "start": self.cmd_help,
            "help": self.cmd_help,
            "positions": self.cmd_positions,
            "pnl": self.cmd_pnl,
            "orders": self.cmd_orders,
            "balance": self.cmd_balance,
            "fills": self.cmd_fills,
            "summary": self.cmd_summary,
            "alerts": self.cmd_alerts,
            "wallets": self.cmd_wallets,
            "addwallet": self.cmd_addwallet,
            "removewallet": self.cmd_removewallet,
            "status": self.cmd_status,
            "kntq": self.cmd_kntq,
            "lighter": self.cmd_lighter,
            "pump": self.cmd_pump,
            "vvv": self.cmd_vvv,
        }
        for name, fn in handlers.items():
            self.app.add_handler(CommandHandler(name, self._guard(fn), filters=allowed))
        # Anything from another chat is ignored, but logged so you can find your chat ID.
        self.app.add_handler(MessageHandler(~allowed, self._unauthorized))
        self.app.add_error_handler(self._on_error)

    def _guard(self, fn):
        async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            try:
                await fn(update, context)
            except Exception as exc:  # noqa: BLE001
                log.exception("Command failed")
                await self.reply(update, f"⚠️ Error: {escape(str(exc))}")

        return wrapped

    async def _unauthorized(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        log.warning(
            "Ignoring message from unauthorized chat id %s (%s)",
            chat.id if chat else "?",
            chat.username if chat else "?",
        )

    async def _on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("Unhandled error: %s", context.error)

    def _select(self, args: list[str]) -> list[tuple[str, str]]:
        wallets = self.db.wallets()
        if not args:
            return wallets
        key = args[0].lower()
        return [w for w in wallets if w[0] == key or w[1].lower() == key]

    async def _for_wallets(self, update: Update, args: list[str], render) -> None:
        wallets = self._select(args)
        if not wallets:
            await self.reply(update, "No matching wallets. Add one with /addwallet 0x… label")
            return
        results = await asyncio.gather(*(render(a, l) for a, l in wallets), return_exceptions=True)
        parts = []
        for (address, label), res in zip(wallets, results):
            if isinstance(res, Exception):
                parts.append(f"{fmt.head(label)} ⚠️ {escape(str(res))}")
            else:
                parts.append(res)
        await self.reply(update, "\n\n".join(parts))

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.reply(update, HELP)

    async def cmd_positions(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        mids = await self.hl.all_mids()

        async def render(address: str, label: str) -> str:
            return fmt.fmt_positions(label, await self.hl.user_state(address), mids)

        await self._for_wallets(update, context.args, render)

    async def cmd_pnl(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        async def render(address: str, label: str) -> str:
            return fmt.fmt_pnl(label, await self.hl.user_state(address))

        await self._for_wallets(update, context.args, render)

    async def cmd_orders(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        async def render(address: str, label: str) -> str:
            orders = await self.hl.frontend_open_orders(address)
            self.router.update_order_cache(address, orders)
            return fmt.fmt_orders(label, orders)

        await self._for_wallets(update, context.args, render)

    async def cmd_balance(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        async def render(address: str, label: str) -> str:
            state, spot = await asyncio.gather(
                self.hl.user_state(address), self.hl.spot_user_state(address)
            )
            try:
                portfolio = await self.hl.portfolio(address)
            except Exception:  # noqa: BLE001
                portfolio = None
            return fmt.fmt_balance(label, state, spot, total_value(portfolio, state, spot))

        await self._for_wallets(update, context.args, render)

    async def cmd_fills(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        args = list(context.args)
        limit = 10
        for a in list(args):
            if a.isdigit():
                limit = max(1, min(50, int(a)))
                args.remove(a)

        async def render(address: str, label: str) -> str:
            fills = await self.hl.user_fills(address)
            return fmt.fmt_fills(label, fills, self.config.timezone, limit)

        await self._for_wallets(update, args, render)

    async def cmd_summary(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        weekly = bool(context.args) and context.args[0].lower().startswith("week")
        await self.reply(
            update, await build_summary(self.db, self.hl, update_baseline=False, weekly=weekly)
        )

    async def cmd_alerts(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        args = context.args
        if len(args) >= 2:
            name, raw = args[0].lower(), " ".join(args[1:]).strip().lower()
            if name not in SETTINGS:
                await self.reply(update, f"Unknown setting <code>{escape(name)}</code>.")
                return
            typ, _ = SETTINGS[name]
            if typ is bool:
                if raw not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
                    await self.reply(update, "Use on or off.")
                    return
                value = raw in ("on", "true", "1", "yes")
            elif typ is float:
                try:
                    value = float(raw)
                except ValueError:
                    await self.reply(update, "That needs a number.")
                    return
                if value < 0:
                    await self.reply(update, "That needs a positive number.")
                    return
            elif name == "weekly":
                try:
                    weekly = parse_weekly(raw)
                except ConfigError as exc:
                    await self.reply(update, escape(str(exc)))
                    return
                value = "off" if weekly is None else f"{WEEKDAYS[weekly[0]]} {weekly[1].strftime('%H:%M')}"
            else:
                try:
                    at = parse_hhmm(raw)
                except ConfigError as exc:
                    await self.reply(update, escape(str(exc)))
                    return
                value = "off" if at is None else at.strftime("%H:%M")
            self.db.set(name, value)
            if name in ("summary", "weekly"):
                self.schedule_summary()
            await self.reply(update, f"✅ <b>{name}</b> set to <b>{escape(self._show(value))}</b>")
            return

        lines = ["<b>Alert settings</b>"]
        for name, (typ, desc) in SETTINGS.items():
            lines.append(f"<code>{name}</code> = <b>{escape(self._show(self.db.get(name)))}</b>  {escape(desc)}")
        lines.append("\nChange with <code>/alerts name value</code>, e.g. <code>/alerts liq_pct 8</code>")
        await self.reply(update, "\n".join(lines))

    @staticmethod
    def _show(value) -> str:
        if isinstance(value, bool):
            return "on" if value else "off"
        if isinstance(value, float):
            return f"{value:g}"
        return str(value)

    async def cmd_wallets(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        wallets = self.db.wallets()
        if not wallets:
            await self.reply(update, "No wallets yet. Add one with /addwallet 0x… label")
            return
        lines = ["<b>Watched wallets</b>"]
        for address, label in wallets:
            stream = self.streams.streams.get(address)
            dot = "🟢" if stream and stream.connected else "🔴"
            lines.append(f"{dot} <b>{escape(label)}</b> <code>{address}</code>")
        await self.reply(update, "\n".join(lines))

    async def cmd_addwallet(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        args = context.args
        if not args:
            await self.reply(update, "Usage: /addwallet 0x… [label]")
            return
        address = args[0].strip()
        if len(address.removeprefix("0x")) == 64:
            await self.reply(
                update,
                "⛔ That looks like a <b>private key</b>, not an address. Don't share it anywhere. "
                "Delete that message, and if it's a real key, move your funds to a new wallet.",
            )
            return
        if not is_address(address):
            await self.reply(update, "That isn't a valid address (0x followed by 40 hex characters).")
            return
        address = address.lower()
        label = (args[1] if len(args) > 1 else fmt.short(address))[:32]
        self.db.add_wallet(address, label)
        self.streams.ensure(address)
        await self.reply(update, f"✅ Watching <b>{escape(label)}</b> <code>{address}</code>")

    async def cmd_removewallet(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not context.args:
            await self.reply(update, "Usage: /removewallet label-or-address")
            return
        address = self.db.remove_wallet(context.args[0])
        if not address:
            await self.reply(update, "No such wallet.")
            return
        await self.streams.remove(address)
        env_addrs = {a for a, _ in self.config.wallets}
        note = (
            "\nIt is also in HL_WALLETS, so it comes back on restart unless you remove it there."
            if address in env_addrs
            else ""
        )
        await self.reply(update, f"🗑 Stopped watching <code>{address}</code>{note}")

    async def cmd_kntq(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.reply(update, escape(await kinetiq.digest()))

    async def cmd_lighter(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.reply(update, "Collecting Lighter data, this takes about a minute…")
        await self.reply(update, escape(await lighter.digest()))

    async def cmd_pump(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.reply(update, escape(await self._pump_digest_text()))

    async def cmd_vvv(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self.reply(update, escape(await venice.digest()))

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        now = time.time()
        lines = [
            "<b>Status</b>",
            f"Network: {'testnet' if self.config.testnet else 'mainnet'}",
            f"Uptime: {int((now - self.started_at) // 3600)}h {int((now - self.started_at) % 3600 // 60)}m",
        ]
        m = self.monitor
        if m.last_ok:
            lines.append(f"Monitor: last check {int(now - m.last_ok)}s ago")
        else:
            lines.append(f"Monitor: no successful check yet {escape(m.last_error or '')}")
        for address, label in self.db.wallets():
            s = self.streams.streams.get(address)
            if not s:
                lines.append(f"🔴 {escape(label)}: no stream")
                continue
            age = f", last msg {int(now - s.last_message_at)}s ago" if s.last_message_at else ""
            lines.append(
                f"{'🟢' if s.connected else '🔴'} {escape(label)}: "
                f"{'connected' if s.connected else 'reconnecting'}{age}, {s.reconnects} reconnects"
            )
        await self.reply(update, "\n".join(lines))

    def run(self) -> None:
        self.app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True)
