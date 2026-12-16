import copy
import datetime as dt
import json
from pathlib import Path

from hlbot import venice

FIXTURE = Path(__file__).parent / "fixtures" / "venice_2026-12-16.json"


def load():
    """Live Venice, Base, DefiLlama and Hyperliquid data captured 16 Dec 2026 (trimmed)."""
    d = json.loads(FIXTURE.read_text())
    return dt.datetime.fromisoformat(d.pop("now")), d


def test_weekly_digest_from_live_snapshot():
    now, data = load()
    text = venice.build(data, now)
    assert "Week of 9 Dec – 15 Dec 2026 (UTC)" in text
    assert "• Burned 12.92K VVV, down 58.6% vs last week (31.18K)" in text
    assert "Worth $298.21K, down 60.3% vs last week ($751.68K)" in text
    assert "0.026% of circulating (49.86M)" in text
    assert "Last 4 weeks: 58.79K VVV (oldest to newest: 7.37K → 7.32K → 31.18K → 12.92K)" in text
    assert "burns on 7 of 7 days" in text
    assert "burns offset 34% of them" in text
    assert "Net supply this week: +25.43K VVV (inflationary)" in text
    assert "December so far: 45.95K VVV ($1.10M) · all of November: 54.13K VVV ($1.18M)" in text
    assert "Total burned: 34.03M VVV, 29.5% of all VVV ever minted" in text
    assert "Staked 32.44M VVV (39.9% of supply) · APR 5.84%" in text
    assert "DIEM supply 37.44K of 39.50K target" in text
    assert "Market cap $1.20B · circulating 49.86M of 81.36M VVV" in text
    assert "⚠️ Stood out this week\n• Nothing unusual" in text
    assert len(text) < 4000


def test_last_weeks_discretionary_burn_stands_out():
    now, data = load()
    text = venice.build(data, now - dt.timedelta(days=7))
    assert "7 Dec: $574.21K burned" in text and "monthly discretionary burn" in text


def test_failed_source_only_blanks_its_section():
    now, data = load()
    data["onchain"] = RuntimeError("down")
    data["venice"] = RuntimeError("down")
    text = venice.build(data, now)
    assert "• Burned $298.21K of VVV, down 60.3% vs last week ($751.68K)" in text
    assert "Staking" not in text and "Net supply" not in text
    assert "Unavailable this run: onchain, venice" in text


def test_no_alerts_on_a_normal_day():
    now, data = load()
    state = {}
    assert venice.check_alerts(data, now, state) == []
    assert state["burned"] == data["burned_now"]


def test_alerts_fire_on_abnormal_moves():
    now, data = load()
    d = copy.deepcopy(data)
    state = {"burned": d["burned_now"] - 22_000,
             "staked": {(now - dt.timedelta(hours=25)).isoformat(timespec="hours"): d["venice"]["staked"] * 1.05}}
    d["burns"][-2]["v"] = 0
    d["price"][-1]["c"] = d["price"][-2]["c"] * 1.2
    alerts = venice.check_alerts(d, now, state)
    keys = [k.split(":")[1] for k, _ in alerts]
    assert keys == ["big_burn", "no_burn", "price", "unstake"]
    assert any("Venice just burned 22.00K VVV" in m for _, m in alerts)
    assert any("VVV +20.0% since yesterday's close" in m for _, m in alerts)
