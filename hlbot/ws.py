"""Hyperliquid WebSocket listener with automatic reconnect.

One connection per wallet: the ``orderUpdates`` and ``userEvents`` channels
don't say which user a message belongs to, so sharing a connection between
wallets would make events ambiguous.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time

import websockets

from .alerts import AlertRouter

log = logging.getLogger(__name__)

PING_INTERVAL = 50  # Hyperliquid closes idle connections after 60s
MAX_BACKOFF = 60


class WalletStream:
    def __init__(self, ws_url: str, address: str, router: AlertRouter):
        self.ws_url = ws_url
        self.address = address
        self.router = router
        self.connected = False
        self.last_message_at: float | None = None
        self.reconnects = 0
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"ws:{self.address}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.connected = False

    def subscriptions(self) -> list[dict]:
        return [
            {"type": "userFills", "user": self.address},
            {"type": "orderUpdates", "user": self.address},
            {"type": "userEvents", "user": self.address},
        ]

    async def _run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with websockets.connect(
                    self.ws_url, ping_interval=None, open_timeout=20, max_size=2**24
                ) as ws:
                    for sub in self.subscriptions():
                        await ws.send(json.dumps({"method": "subscribe", "subscription": sub}))
                    self.connected = True
                    backoff = 1.0
                    log.info("WebSocket connected for %s", self.address)
                    pinger = asyncio.create_task(self._ping(ws))
                    try:
                        async for raw in ws:
                            self.last_message_at = time.time()
                            await self._dispatch(raw)
                    finally:
                        pinger.cancel()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep the listener alive
                log.warning("WebSocket for %s dropped: %s", self.address, exc)
            self.connected = False
            self.reconnects += 1
            delay = min(MAX_BACKOFF, backoff) * (0.8 + random.random() * 0.4)
            log.info("Reconnecting %s in %.1fs", self.address, delay)
            await asyncio.sleep(delay)
            backoff *= 2

    async def _ping(self, ws) -> None:
        while True:
            await asyncio.sleep(PING_INTERVAL)
            await ws.send(json.dumps({"method": "ping"}))

    async def _dispatch(self, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            log.debug("Non-JSON message: %r", raw[:200])
            return
        channel = msg.get("channel")
        data = msg.get("data")
        try:
            if channel == "userFills":
                user = (data.get("user") or "").lower()
                if user and user != self.address:
                    return
                await self.router.on_fills(
                    self.address, data.get("fills", []), bool(data.get("isSnapshot"))
                )
            elif channel == "orderUpdates":
                await self.router.on_order_updates(self.address, data or [])
            elif channel in ("userEvents", "user"):
                await self.router.on_user_event(self.address, data or {})
            elif channel == "error":
                log.error("Hyperliquid WS error for %s: %s", self.address, data)
        except Exception:  # noqa: BLE001 - one bad message must not kill the stream
            log.exception("Failed to handle %s message", channel)


class StreamManager:
    def __init__(self, ws_url: str, router: AlertRouter):
        self.ws_url = ws_url
        self.router = router
        self.streams: dict[str, WalletStream] = {}

    def ensure(self, address: str) -> None:
        if address not in self.streams:
            self.streams[address] = WalletStream(self.ws_url, address, self.router)
        self.streams[address].start()

    async def remove(self, address: str) -> None:
        stream = self.streams.pop(address, None)
        if stream:
            await stream.stop()

    async def stop_all(self) -> None:
        for address in list(self.streams):
            await self.remove(address)
