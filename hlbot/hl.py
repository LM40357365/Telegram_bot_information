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


class HyperliquidClient:
    def __init__(self, api_url: str, timeout: float = 15.0):
        self.api_url = api_url
        self.timeout = timeout
        self._info: Info | None = None
        self._lock = threading.Lock()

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

        return await asyncio.to_thread(run)

    async def user_state(self, address: str) -> dict:
        return await self._call("user_state", address)

    async def spot_user_state(self, address: str) -> dict:
        return await self._call("spot_user_state", address)

    async def frontend_open_orders(self, address: str) -> list[dict]:
        return await self._call("frontend_open_orders", address)

    async def all_mids(self) -> dict[str, str]:
        return await self._call("all_mids")

    async def user_fills(self, address: str) -> list[dict]:
        return await self._call("user_fills", address)

    async def fills_since(self, address: str, hours: float = 24) -> list[dict]:
        start = int((time.time() - hours * 3600) * 1000)
        return await self._call("user_fills_by_time", address, start)

    async def funding_since(self, address: str, hours: float = 24) -> list[dict]:
        start = int((time.time() - hours * 3600) * 1000)
        return await self._call("user_funding_history", address, start)
