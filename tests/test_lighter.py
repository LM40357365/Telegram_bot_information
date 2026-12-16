import copy
import datetime as dt
import json
from pathlib import Path

from hlbot import lighter

FIXTURE = Path(__file__).parent / "fixtures" / "lighter_2026-12-16.json"
DAY = 86_400_000


def load():
    """Live Lighter + DefiLlama data captured 16 Dec 2026 08:43 UTC (trimmed)."""
    d = json.loads(FIXTURE.read_text())
    now = dt.datetime.fromisoformat(d.pop("now"))
    d["buybacks"]["days"] = {int(k): v for k, v in d["buybacks"]["days"].items()}
    return now, d


def test_weekly_digest_from_live_snapshot():
    now, data = load()
    text = lighter.build(data, now)
    assert "Week of 9 Dec – 15 Dec 2026 (UTC)" in text
    assert "• Bought 299.20K LIT for $588.53K (avg $1.9670), down 82.5% vs last week (1.71M)" in text
    assert "4,436 fills on 7 of 7 days" in text
    assert "= 0.030% of total supply · 0.119% of circulating (251.62M)" in text
    assert "Buybacks were 82% of the week's revenue ($718.61K)" in text
    assert "Treasury holds 4.62M LIT" in text
    assert "• Volume $10.77B, down 45.5% vs last week ($19.76B)" in text
    assert "busiest 9 Dec ($2.11B) · quietest 12 Dec ($959.72M)" in text
    assert "• Open interest $326.18M (-2.6% over the week)" in text
    assert "• TVL $708.74M now, +2.7% over the week" in text
    assert "Net deposits $37.39M" in text and "last week -$19.97M" in text
    assert "• Revenue $718.61K, down 55.9% vs last week ($1.63M)" in text
    assert "Fee rate 1.07 bps of volume" in text
    assert "Average buyback price $1.9670 this week vs $2.0843 last week" in text
    assert "Market cap $541.19M · FDV $2.15B" in text
    assert "⚠️ Stood out this week\n• Nothing unusual" in text
    assert len(text) < 4000


def test_failed_source_only_blanks_its_section():
    now, data = load()
    data["buybacks"] = RuntimeError("down")
    data["llama"] = RuntimeError("down")
    text = lighter.build(data, now)
    assert "LIT buybacks" not in text and "Market cap" not in text
    assert "• Volume $10.77B" in text
    assert "Unavailable this run: buybacks, llama" in text


def test_aggregate_buys_only_counts_treasury_bids():
    trades = [
        {"bid_account_id": 0, "ask_account_id": 5, "timestamp": 1797410376274, "size": "10", "usd_amount": "20"},
        {"bid_account_id": 0, "ask_account_id": 6, "timestamp": 1797410376000, "size": "5", "usd_amount": "11"},
        {"bid_account_id": 7, "ask_account_id": 0, "timestamp": 1797410375000, "size": "99", "usd_amount": "99"},
    ]
    days = lighter.aggregate_buys(trades)
    assert days == {1797379200000: {"lit": 15.0, "usd": 31.0, "trades": 2}}


def test_no_alerts_on_a_normal_day():
    now, data = load()
    state = {}
    assert lighter.check_alerts(data, now, state) == []
    assert state["treasury_lit"] == data["treasury_lit"]


def test_alerts_fire_on_abnormal_moves():
    now, data = load()
    d = copy.deepcopy(data)
    d["volume"][-1]["v"] *= 5                      # volume spike
    d["open_interest"][-1]["v"] = d["open_interest"][-2]["v"] * 1.5
    d["outflow"][-1]["v"] = d["inflow"][-1]["v"] + 0.05 * d["llama"]["tvl"][-1]["v"]
    d["lit"]["change_24h"] = -22.0
    d["buybacks"]["last_buy_ms"] = int(now.timestamp() * 1000) - 30 * 3_600_000
    state = {"treasury_lit": d["treasury_lit"] * 2}  # balance halved since the last check
    keys = [k.split(":")[1] for k, _ in lighter.check_alerts(d, now, state)]
    assert keys == ["vol_spike", "oi", "outflow", "lit_price", "buyback_gap", "treasury"]
    msgs = dict(lighter.check_alerts(d, now, {"treasury_lit": d["treasury_lit"] * 2}))
    assert any("quarterly burn" in m for m in msgs.values())
    assert any("LIT -22.0% in 24h" in m for m in msgs.values())


def test_weekly_anomalies_list_unusual_days():
    now, data = load()
    week = lighter.Week(now)
    d = copy.deepcopy(data)
    day = week.start_ms + 2 * DAY
    for p in d["volume"]:
        if p["t"] == day:
            p["v"] *= 6
    d["buybacks"]["days"].pop(day, None)
    text = lighter.build(d, now)
    assert "• 11 Dec: volume" in text and "the 30-day median" in text
    assert "• 11 Dec: no LIT buybacks" in text
