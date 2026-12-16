import copy
import datetime as dt
import json
from pathlib import Path

from hlbot import pump

FIXTURE = Path(__file__).parent / "fixtures" / "pump_2026-12-16.json"
DAY = 86_400_000


def load():
    """Live pump.fun, DefiLlama, Hyperliquid and Solana data captured 16 Dec 2026 (trimmed)."""
    d = json.loads(FIXTURE.read_text())
    return dt.datetime.fromisoformat(d.pop("now")), d


def test_parse_pump_page():
    row = {"date": "2026-12-15", "revenueUsd": 10.0, "buybacksUsd": 5.0, "isPartial": False}
    page = ('<script>self.__next_f.push([1,"{\\"days\\":[' + json.dumps(row, separators=(",", ":")).replace('"', '\\"')
            + ']},\\"circulatingSupply\\":399.5,\\"currentMarketCap\\":917.8"])</script>')
    out = pump.parse_pump_page(page)
    assert out["days"] == [row] and out["circulating"] == 399.5 and out["mcap"] == 917.8


def test_weekly_digest_from_live_snapshot():
    now, data = load()
    text = pump.build(data, now, {})
    assert "Week of 9 Dec – 15 Dec 2026 (UTC)" in text
    assert "• Buybacks $3.20M, up 7.9% vs last week ($2.97M)" in text
    assert "buybacks on 7 of 7 days" in text
    assert "Last 4 weeks: $13.54M (oldest to newest: $3.85M → $3.52M → $2.97M → $3.20M)" in text
    assert "• 1.34B PUMP bought, up 11.4% vs last week (1.20B)" in text
    assert "Paid 55.26K SOL in 11,250 buyback transactions" in text
    assert "0.336% of circulating (399.46B)" in text
    assert "Buybacks were 49.3% of revenue ($6.50M); the target is 50%" in text
    assert "All-time buybacks: $522.32M since July 2025" in text
    assert "Revenue $6.50M, up 7.2% vs last week ($6.06M) (pump.fun)" in text
    assert "On-chain supply 816.67B: 183.33B PUMP burned since launch (18.3% of 1T)" in text
    assert "Market cap $917.79M · circulating 399.46B PUMP" in text
    assert "Buybacks at this week's pace = 18.2% of market cap a year" in text
    assert "⚠️ Stood out this week\n• Nothing unusual" in text
    assert len(text) < 4000


def test_defillama_fallback_when_pump_fun_fails():
    now, data = load()
    data["official"] = RuntimeError("blocked")
    text = pump.build(data, now, {})
    assert "Week of 9 Dec – 15 Dec 2026 (UTC)" in text
    assert "• Buybacks $3.18M, up 10.3% vs last week ($2.88M)" in text
    assert "buybacks on 7 of 7 days" in text
    assert "Last 4 weeks: $13.48M (oldest to newest: $3.81M → $3.62M → $2.88M → $3.18M)" in text
    assert "≈ 1.34B PUMP bought (at each day's price), up 11.7% vs last week (1.20B)" in text
    assert "0.380% of circulating (351.30B)" in text
    assert "Buybacks were 42% of total revenue ($7.62M)" in text
    assert "On-chain supply 816.67B: 183.33B PUMP burned since launch (18.3% of 1T)" in text
    assert "Weekly on-chain burn shows once the bot has a week of supply history" in text
    # pump.fun volume lags a day on DefiLlama, so it is compared over its own last 7 days
    assert "pump.fun launchpad $581.46M, up 4.9% vs last week ($554.52M) (7 days to 14 Dec)" in text
    assert "• PumpSwap $904.02M, down 5.2% vs last week ($954.00M)" in text
    assert "Buybacks at this week's pace = 20.4% of market cap a year" in text
    assert "Unavailable this run: official" in text


def test_onchain_burn_with_supply_history():
    now, data = load()
    state = {"supply": {"2026-12-09": data["supply"] + 1.5e9, "2026-12-16": data["supply"]}}
    text = pump.build(data, now, state)
    assert "Burned this week on-chain: 1.50B PUMP" in text


def test_record_supply_keeps_60_days():
    state = {}
    start = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    for i in range(70):
        pump.record_supply(state, start + dt.timedelta(days=i), 1e12 - i)
    assert len(state["supply"]) == 60 and min(state["supply"]) == "2026-01-11"


def test_failed_source_only_blanks_its_section():
    now, data = load()
    data["price"] = RuntimeError("down")
    data["supply"] = RuntimeError("down")
    text = pump.build(data, now, {})
    assert "On-chain supply" not in text and "🪙 PUMP" not in text
    assert "• Buybacks $3.20M" in text and "1.34B PUMP bought" in text
    assert "Unavailable this run: price, supply" in text


def test_no_alerts_on_a_normal_day():
    now, data = load()
    state = {}
    assert pump.check_alerts(data, now, state) == []
    assert state["last_supply"] == data["supply"] and "2026-12-16" in state["supply"]


def test_alerts_fire_on_abnormal_moves():
    now, data = load()
    d = copy.deepcopy(data)
    full = [r for r in d["official"]["days"] if not r["isPartial"]]
    full[-1]["buybacksUsd"] = 0
    full[-2]["buybackPercentage"] = 30.0
    d["revenue"][-1]["v"] *= 3
    d["price"][-1]["c"] = d["price"][-2]["c"] * 0.8
    d["llama"]["tvl"][-1]["v"] = d["llama"]["tvl"][-2]["v"] * 0.8
    state = {"last_supply": d["supply"] - 1e9}
    alerts = pump.check_alerts(d, now, state)
    keys = [k.split(":")[1] for k, _ in alerts]
    assert keys == ["buyback_zero", "revenue_spike", "price", "tvl", "mint"]
    # the share alert looks at the last full day only
    full[-1]["buybacksUsd"], full[-1]["buybackPercentage"] = 400_000.0, 40.0
    alerts = pump.check_alerts(d, now, {})
    assert any(k.startswith("pump:share_low:") and "40.0% of revenue" in m for k, m in alerts)
    assert any("PUMP -20.0% since yesterday's close" in m for _, m in alerts)


def test_weekly_anomalies_list_unusual_days():
    now, data = load()
    d = copy.deepcopy(data)
    week = pump.data_week(d, now)
    day = dt.datetime.fromtimestamp((week.start_ms + 3 * DAY) / 1000, dt.timezone.utc).date().isoformat()
    for r in d["official"]["days"]:
        if r["date"] == day:
            r["buybacksUsd"] *= 4
    text = pump.build(d, now, {})
    assert "• 12 Dec: buybacks" in text and "the 30-day median" in text
