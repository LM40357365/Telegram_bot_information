"""Periodic REST checks: liquidation distance and unrealized PnL thresholds."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass

from . import fmt
from .alerts import AlertRouter, Send
from .db import Database
from .hl import HyperliquidClient

log = logging.getLogger(__name__)

LIQ_RECOVER_FACTOR = 1.25  # warning re-arms once distance > threshold * this
PNL_HYSTERESIS = 0.1  # fraction of a step needed to move back toward zero


@dataclass
class LiqDecision:
    level: int
    alert: str | None  # "warn", "critical", "recovered" or None


def liq_level(dist: float, threshold: float, previous: int) -> LiqDecision:
    """Level 0 = safe, 1 = within threshold, 2 = within half the threshold."""
    if threshold <= 0:
        return LiqDecision(0, None)
    if dist <= threshold / 2:
        level = 2
    elif dist <= threshold:
        # small band so we don't bounce between critical and warn
        level = 2 if previous == 2 and dist <= threshold * 0.6 else 1
    elif dist > threshold * LIQ_RECOVER_FACTOR:
        level = 0
    else:
        level = previous  # inside the hysteresis band: keep the last level
    if level > previous:
        return LiqDecision(level, "critical" if level == 2 else "warn")
    if level == 0 and previous > 0:
        return LiqDecision(0, "recovered")
    return LiqDecision(level, None)


def pnl_bucket(value: float, step: float, previous: int | None) -> int:
    """Which multiple of ``step`` the value has crossed, with hysteresis."""
    if step <= 0:
        return 0
    ratio = value / step
    new = int(math.trunc(ratio))
    if previous is None or new == previous:
        return new
    moving_in = abs(new) < abs(previous) and (new == 0 or (new > 0) == (previous > 0))
    if moving_in and abs(ratio) > abs(previous) - PNL_HYSTERESIS and (ratio > 0) == (previous > 0):
        return previous
    return new


def pnl_message(kind: str, bucket: int, previous: int, step: float) -> str:
    unit = (lambda v: f"${v:,.0f}") if kind == "usd" else (lambda v: f"{v:g}% ROE")
    what = "uPnL" if kind == "usd" else "Return"
    if abs(bucket) > abs(previous) or (bucket != 0 and (bucket > 0) != (previous > 0)):
        sign = "+" if bucket > 0 else "-"
        return f"{what} crossed {sign}{unit(abs(bucket) * step)}"
    return f"{what} back within ±{unit((abs(bucket) + 1) * step)}"


class Monitor:
    def __init__(
        self,
        db: Database,
        hl: HyperliquidClient,
        router: AlertRouter,
        send: Send,
        interval: float,
    ):
        self.db = db
        self.hl = hl
        self.router = router
        self.send = send
        self.interval = interval
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self._task: asyncio.Task | None = None
        self._failures = 0

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="monitor")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while True:
            try:
                await self.check_all()
                self.last_ok = time.time()
                self.last_error = None
                self._failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._failures += 1
                self.last_error = str(exc)
                log.warning("Monitor check failed: %s", exc)
                if self._failures == 10:
                    await self.send(
                        "⚠️ Can't reach the Hyperliquid API for a while; "
                        f"liquidation/PnL checks are paused. Last error: {exc}"
                    )
            await asyncio.sleep(self.interval)

    async def check_all(self) -> None:
        wallets = self.db.wallets()
        if not wallets:
            return
        mids = await self.hl.all_mids()
        for address, label in wallets:
            state, orders = await asyncio.gather(
                self.hl.user_state(address), self.hl.frontend_open_orders(address)
            )
            self.router.update_order_cache(address, orders)
            await self.evaluate(address, label, state, mids)

    async def evaluate(self, address: str, label: str, state: dict, mids: dict) -> None:
        positions = fmt.positions(state)
        open_coins = set()
        liq_on, pnl_on = self.db.get("liq"), self.db.get("pnl")
        liq_pct = self.db.get("liq_pct")
        steps = {"usd": self.db.get("pnl_usd"), "pct": self.db.get("pnl_pct")}

        for p in positions:
            coin = p.get("coin", "?")
            open_coins.add(coin)
            szi = fmt.f(p.get("szi"))
            side = 1 if szi > 0 else -1
            mid = fmt.f(mids.get(coin)) or None

            # -- liquidation distance
            dist = fmt.liq_distance_pct(p, mid)
            key = f"liq:{address}:{coin}"
            prev = self.db.get_state(key, {"level": 0, "side": side})
            prev_level = prev["level"] if prev.get("side") == side else 0
            if dist is not None:
                d = liq_level(dist, liq_pct, prev_level)
                self.db.set_state(key, {"level": d.level, "side": side})
                if liq_on and d.alert in ("warn", "critical"):
                    await self.send(fmt.fmt_liq_warning(label, p, mid, dist, d.alert == "critical"))
                elif liq_on and d.alert == "recovered":
                    await self.send(fmt.fmt_liq_recovered(label, coin, dist))

            # -- PnL thresholds
            key = f"pnl:{address}:{coin}"
            prev = self.db.get_state(key)
            if prev and prev.get("side") != side:
                prev = None  # position flipped: start fresh
            values = {
                "usd": fmt.f(p.get("unrealizedPnl")),
                "pct": fmt.f(p.get("returnOnEquity")) * 100,
            }
            new_state = {"side": side}
            messages = []
            for kind, value in values.items():
                old = prev.get(kind) if prev else None
                bucket = pnl_bucket(value, steps[kind], old)
                new_state[kind] = bucket
                if old is not None and bucket != old and steps[kind] > 0:
                    messages.append(pnl_message(kind, bucket, old, steps[kind]))
            self.db.set_state(key, new_state)
            if pnl_on and messages:
                await self.send(fmt.fmt_pnl_alert(label, p, " · ".join(messages)))

        # forget state for positions that were closed
        for prefix in ("liq", "pnl"):
            for key in self.db.state_keys(f"{prefix}:{address}:"):
                if key.split(":", 2)[2] not in open_coins:
                    self.db.delete_state(key)
