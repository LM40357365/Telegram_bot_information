"""Async wrapper around the read-only parts of the Hyperliquid SDK.

Only the ``Info`` client is used: no exchange client, no signing, no keys.
The SDK is synchronous (``requests``), so calls run in a worker thread.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from hyperliquid.info import Info

log = logging.getLogger(__name__)

DEX_CACHE_SECONDS = 3600
SUM_FIELDS = ("accountValue", "totalNtlPos", "totalRawUsd", "totalMarginUsed")


def merge_states(states: list[dict]) -> dict:
    """Combine clearinghouseState responses from several perp dexes into one."""
    def fsum(values) -> str:
        total = 0.0
        for v in values:
            try:
                total += float(v)
            except (TypeError, ValueError):
                pass
        return str(total)

    states = [s for s in states if s]
    if len(states) == 1:
        return states[0]
    merged: dict = {
        "assetPositions": [ap for s in states for ap in s.get("assetPositions") or []],
        "marginSummary": {
            k: fsum(s.get("marginSummary", {}).get(k) for s in states) for k in SUM_FIELDS
        },
        "crossMarginSummary": {
            k: fsum(s.get("crossMarginSummary", {}).get(k) for s in states) for k in SUM_FIELDS
        },
        "crossMaintenanceMarginUsed": fsum(s.get("crossMaintenanceMarginUsed") for s in states),
        "withdrawable": fsum(s.get("withdrawable") for s in states),
    }
    if states:
        merged["time"] = states[0].get("time")
    return merged


class HyperliquidClient:
    def __init__(self, api_url: str, timeout: float = 15.0):
        self.api_url = api_url
        self.timeout = timeout
        self._info: Info | None = None
        self._lock = threading.Lock()
        self._dexs: list[str] | None = None
        self._dexs_at = 0.0
        # requests' connection pool holds 10 connections; stay under it
        self._sem = asyncio.Semaphore(8)

    def _client(self) -> Info:
        # Info() fetches market metadata on construction, so build it lazily
        # and retry on the next call if the API was unreachable.
        with self._lock:
            if self._info is None:
                self._info = Info(self.api_url, skip_ws=True, timeout=self.timeout)
            return self._info

    async def _call(self, method: str, *args: Any) -> Any:
        def run() -> Any:
            return getattr(self._client(), method)(*args)

        async with self._sem:
            return await asyncio.to_thread(run)

    async def perp_dexs(self) -> list[str]:
        """All perp dexes: "" (main) plus builder-deployed (HIP-3) ones like "xyz".

        Cached for an hour. Falls back to the main dex if the call fails.
        """
        now = time.time()
        if self._dexs is None or now - self._dexs_at > DEX_CACHE_SECONDS:
            try:
                raw = await self._call("perp_dexs")
                self._dexs = [""] + [d["name"] for d in raw or [] if d and d.get("name")]
                self._dexs_at = now
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not list perp dexes: %s", exc)
                if self._dexs is None:
                    return [""]
        return self._dexs

    async def _per_dex(self, method: str, *args: Any) -> list[Any]:
        dexs = await self.perp_dexs()
        results = await asyncio.gather(
            *(self._call(method, *args, dex) for dex in dexs), return_exceptions=True
        )
        if isinstance(results[0], Exception):
            raise results[0]  # the main dex must work
        out = []
        for dex, res in zip(dexs, results):
            if isinstance(res, Exception):
                log.warning("%s failed for dex %r: %s", method, dex, res)
                continue
            out.append(res)
        return out

    async def user_state(self, address: str) -> dict:
        """clearinghouseState merged over every perp dex."""
        return merge_states(await self._per_dex("user_state", address))

    async def spot_user_state(self, address: str) -> dict:
        return await self._call("spot_user_state", address)

    async def frontend_open_orders(self, address: str) -> list[dict]:
        return [o for orders in await self._per_dex("frontend_open_orders", address) for o in orders or []]

    async def all_mids(self) -> dict[str, str]:
        mids: dict[str, str] = {}
        for part in await self._per_dex("all_mids"):
            mids.update(part or {})
        return mids

    async def user_fills(self, address: str) -> list[dict]:
        return await self._call("user_fills", address)

    async def fills_since(self, address: str, hours: float = 24) -> list[dict]:
        """All fills in the window, paging past the API's 2000-per-call limit."""
        start = int((time.time() - hours * 3600) * 1000)
        end: int | None = None
        out: list[dict] = []
        seen: set = set()
        for _ in range(10):  # the API keeps at most 10k recent fills anyway
            args = (address, start) if end is None else (address, start, end)
            page = await self._call("user_fills_by_time", *args) or []
            new = [x for x in page if (x.get("tid"), x.get("time")) not in seen]
            seen.update((x.get("tid"), x.get("time")) for x in new)
            out.extend(new)
            if len(page) < 2000 or not new:
                break
            times = [int(x.get("time", 0)) for x in page]
            if times[0] <= times[-1]:
                start = times[-1] + 1  # ascending: continue after the newest
            else:
                end = times[-1] - 1  # descending: continue before the oldest
        return out

    async def portfolio(self, address: str) -> dict[str, dict]:
        """Account value and PnL history per window ("day", "week", ...).

        This is what the Hyperliquid app shows as total account value: perps
        on every dex plus spot balances.
        """
        raw = await self._call("portfolio", address)
        return {period: data for period, data in raw or []}

    async def funding_since(self, address: str, hours: float = 24) -> list[dict]:
        start = int((time.time() - hours * 3600) * 1000)
        return await self._call("user_funding_history", address, start)
