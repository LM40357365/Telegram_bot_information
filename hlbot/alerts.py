"""Turns raw WebSocket events into deduplicated Telegram alerts."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Awaitable, Callable

from . import fmt
from .db import Database

log = logging.getLogger(__name__)

Send = Callable[[str], Awaitable[None]]

# Partial fills of one order arriving within this window are merged.
FILL_BATCH_SECONDS = 2.0


class AlertRouter:
    def __init__(self, db: Database, send: Send, fill_batch_seconds: float = FILL_BATCH_SECONDS):
        self.db = db
        self.send = send
        self.fill_batch_seconds = fill_batch_seconds
        # address -> oid -> frontend order (to know if a trigger was a TP or SL)
        self.order_cache: dict[str, dict[int, dict]] = defaultdict(dict)
        self._pending: dict[tuple[str, object], list[dict]] = {}
        self._flush_tasks: set[asyncio.Task] = set()

    def update_order_cache(self, address: str, orders: list[dict]) -> None:
        cache = self.order_cache[address]
        for o in orders:
            if "oid" in o:
                cache[o["oid"]] = o
            for child in o.get("children") or []:
                if "oid" in child:
                    cache[child["oid"]] = child
        # keep the cache bounded
        if len(cache) > 2000:
            for oid in sorted(cache)[: len(cache) - 2000]:
                cache.pop(oid, None)

    # -- fills -----------------------------------------------------------
    async def on_fills(self, address: str, fills: list[dict], is_snapshot: bool) -> None:
        if is_snapshot:
            # Historic fills sent on (re)subscribe: remember them, don't alert.
            for x in fills:
                self.db.mark_sent(f"fill:{address}:{x.get('tid')}")
            return
        new = [x for x in fills if self.db.mark_sent(f"fill:{address}:{x.get('tid')}")]
        if not new:
            return
        for x in new:
            key = (address, x.get("oid") or x.get("tid"))
            if key in self._pending:
                self._pending[key].append(x)
                continue
            self._pending[key] = [x]
            task = asyncio.create_task(self._flush_fills(key))
            self._flush_tasks.add(task)
            task.add_done_callback(self._flush_tasks.discard)

    async def _flush_fills(self, key: tuple[str, object]) -> None:
        await asyncio.sleep(self.fill_batch_seconds)
        batch = self._pending.pop(key, [])
        if not batch:
            return
        address = key[0]
        agg = fmt.aggregate_fills(batch)
        if not (self.db.get("fills") or agg.get("liquidation")):
            return
        await self.send(fmt.fmt_fill_alert(self.db.label(address), agg))

    # -- orders ----------------------------------------------------------
    async def on_order_updates(self, address: str, updates: list[dict]) -> None:
        for u in updates:
            order = u.get("order", {})
            oid = order.get("oid")
            status = u.get("status", "")
            if status == "open":
                # remember basic info so later cancel alerts can show details
                self.order_cache[address].setdefault(oid, order)
                continue
            if status in fmt.QUIET_ORDER_STATUSES:
                continue
            if not self.db.mark_sent(f"order:{address}:{oid}:{status}"):
                continue
            if not self.db.get("orders"):
                continue
            known = self.order_cache[address].get(oid)
            await self.send(fmt.fmt_order_alert(self.db.label(address), u, known))

    # -- user events (funding, liquidation) -------------------------------
    async def on_user_event(self, address: str, data: dict) -> None:
        if "funding" in data:
            fu = data["funding"]
            key = f"funding:{address}:{fu.get('coin')}:{fu.get('time')}"
            if not self.db.mark_sent(key):
                return
            if self.db.get("funding") and abs(fmt.f(fu.get("usdc"))) >= self.db.get("funding_min"):
                await self.send(fmt.fmt_funding_alert(self.db.label(address), fu))
        elif "liquidation" in data:
            liq = data["liquidation"]
            if self.db.mark_sent(f"liq:{address}:{liq.get('lid')}"):
                # always sent, regardless of settings
                await self.send(fmt.fmt_liquidation_event(self.db.label(address), liq))
        # "fills" also arrive here, but the userFills channel already covers them.
