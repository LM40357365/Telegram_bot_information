import json

from conftest import ADDR, position, state

from hlbot.bot import split_message
from hlbot.summary import summarize_wallet
from hlbot.ws import WalletStream


def test_split_message():
    text = "\n\n".join("x" * 1500 for _ in range(5))
    chunks = split_message(text, 4000)
    assert all(len(c) <= 4000 for c in chunks) and "".join(chunks).count("x") == 7500


def test_summary():
    out = summarize_wallet(
        "main",
        state(position(upnl="10"), account="1100"),
        [{"closedPnl": "50", "fee": "2", "sz": "1", "px": "100"}],
        [{"delta": {"usdc": "-1"}}],
        1000.0,
    )
    assert "+$100.00 (+10.00%)" in out and "Net 24h +$47.00" in out


class Recorder:
    def __init__(self):
        self.calls = []

    async def on_fills(self, *a):
        self.calls.append(("fills", a))

    async def on_order_updates(self, *a):
        self.calls.append(("orders", a))

    async def on_user_event(self, *a):
        self.calls.append(("events", a))


async def test_ws_dispatch():
    rec = Recorder()
    s = WalletStream("wss://x", ADDR, rec)
    await s._dispatch(json.dumps({"channel": "userFills", "data": {"user": ADDR, "isSnapshot": True, "fills": []}}))
    await s._dispatch(json.dumps({"channel": "userFills", "data": {"user": "0xother", "fills": []}}))
    await s._dispatch(json.dumps({"channel": "orderUpdates", "data": [{"status": "open"}]}))
    await s._dispatch(json.dumps({"channel": "user", "data": {"funding": {}}}))
    await s._dispatch(json.dumps({"channel": "pong"}))
    await s._dispatch("not json")
    assert [c[0] for c in rec.calls] == ["fills", "orders", "events"]
    assert rec.calls[0][1][2] is True
