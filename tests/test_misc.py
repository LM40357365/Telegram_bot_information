import json

from conftest import ADDR, position, state

from hlbot.bot import split_message
from hlbot.summary import summarize_wallet
from hlbot.ws import WalletStream


def test_split_message():
    text = "\n\n".join("x" * 1500 for _ in range(5))
    chunks = split_message(text, 4000)
    assert all(len(c) <= 4000 for c in chunks) and "".join(chunks).count("x") == 7500


PORTFOLIO = {
    "day": {
        "accountValueHistory": [[1, "583124.19"], [2, "575333.10"]],
        "pnlHistory": [[1, "0.0"], [2, "-7791.09"]],
    },
    "week": {
        "accountValueHistory": [[1, "497488.39"], [2, "575333.10"]],
        "pnlHistory": [[1, "0.0"], [2, "77844.71"]],
    },
}


def test_summary_uses_total_account_value():
    # all funds in spot USDC, no perp positions: perp accountValue is 0
    out = summarize_wallet(
        "main",
        state(account="0"),
        [{"closedPnl": "50", "fee": "2", "sz": "1", "px": "100"}],
        [{"delta": {"coin": "xyz:MSTR", "usdc": "-1"}}, {"delta": {"coin": "BTC", "usdc": "0.5"}}],
        PORTFOLIO,
    )
    assert "Account value $575,333.10 · -$7,791.09 (-1.34%) in 24h" in out
    assert "PnL 24h -$7,791.09" in out
    assert "Funding 24h: xyz:MSTR -$1.00, BTC +$0.50 (2 payments)" in out
    assert "$0.00" not in out.split("\n")[1]


def test_summary_without_portfolio_falls_back_to_spot():
    spot = {"balances": [{"coin": "USDC", "total": "1000"}, {"coin": "HYPE", "total": "1"}]}
    out = summarize_wallet("main", state(account="50"), [], [], None, "24h", spot)
    assert "Account value $1,050.00" in out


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


def test_merge_states_across_dexes():
    from hlbot.hl import merge_states

    main = state(position(coin="BTC"), account="100")
    xyz = state(position(coin="xyz:MSTR", szi="-5"), account="50")
    m = merge_states([main, xyz])
    assert [ap["position"]["coin"] for ap in m["assetPositions"]] == ["BTC", "xyz:MSTR"]
    assert float(m["marginSummary"]["accountValue"]) == 150
    assert merge_states([main]) is main


async def test_client_queries_every_dex(monkeypatch):
    from hlbot.hl import HyperliquidClient

    calls = []

    class FakeInfo:
        def perp_dexs(self):
            return [None, {"name": "xyz"}]

        def user_state(self, address, dex=""):
            calls.append(dex)
            coin = "xyz:MSTR" if dex else "BTC"
            return state(position(coin=coin), account="10")

        def all_mids(self, dex=""):
            return {"xyz:MSTR": "80"} if dex else {"BTC": "100"}

    c = HyperliquidClient("http://x")
    c._info = FakeInfo()
    s = await c.user_state(ADDR)
    assert sorted(calls) == ["", "xyz"] and len(s["assetPositions"]) == 2
    assert await c.all_mids() == {"BTC": "100", "xyz:MSTR": "80"}


def test_weekly_summary_period():
    out = summarize_wallet("main", state(account="0"), [], [], PORTFOLIO, "7d")
    assert "+$77,844.71 (+15.65%) in 7d" in out and "PnL 7d +$77,844.71" in out


def test_weekly_job_scheduled(config):
    from hlbot.bot import HyperliquidBot

    config.bot_token = "1:abc"
    b = HyperliquidBot(config)
    b.schedule_summary()
    names = sorted(j.name for j in b.app.job_queue.jobs())
    assert names == ["daily_summary", "kinetiq_digest", "lighter_digest", "pump_digest", "venice_digest", "weekly_summary"]
    weekly = b.app.job_queue.get_jobs_by_name("weekly_summary")[0]
    assert weekly.job.trigger.fields[4].expressions[0].first == 0  # APScheduler: Monday = 0
    kntq = b.app.job_queue.get_jobs_by_name("kinetiq_digest")[0]
    assert kntq.job.trigger.fields[4].expressions[0].first == 0
    assert str(kntq.job.trigger.timezone) == "Europe/Amsterdam"
    assert (kntq.job.trigger.fields[5].expressions[0].first, kntq.job.trigger.fields[6].expressions[0].first) == (9, 0)
