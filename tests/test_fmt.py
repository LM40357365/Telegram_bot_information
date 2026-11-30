from zoneinfo import ZoneInfo

from conftest import position, state

from hlbot import fmt


def test_num_and_usd():
    assert fmt.usd(-1234.5) == "-$1,234.50"
    assert fmt.usd(10, sign=True) == "+$10.00"
    assert fmt.num(0.000123456) == "0.000123456"
    assert fmt.num(65000.5) == "65,000.5"
    assert fmt.num(2.5) == "2.5"


def test_liq_distance():
    p = position(liq="90")["position"]
    assert round(fmt.liq_distance_pct(p, 100.0), 6) == 10.0
    assert fmt.liq_distance_pct({"liquidationPx": None}, 100.0) is None


def test_positions_render():
    s = state(position(upnl="12.5", roe="0.125"), position(coin="ETH", szi="0"))
    out = fmt.fmt_positions("main", s, {"BTC": "100"})
    assert "BTC" in out and "LONG" in out and "ETH" not in out
    assert "20.0% away" in out
    assert "+$12.50" in out


def test_aggregate_fills_vwap():
    fills = [
        {"coin": "BTC", "side": "B", "sz": "1", "px": "100", "closedPnl": "0", "fee": "0.1", "oid": 1, "time": 1},
        {"coin": "BTC", "side": "B", "sz": "3", "px": "200", "closedPnl": "5", "fee": "0.2", "oid": 1, "time": 2},
    ]
    agg = fmt.aggregate_fills(fills)
    assert agg["sz"] == 4 and agg["px"] == 175 and agg["closedPnl"] == 5
    out = fmt.fmt_fill_alert("main", agg)
    assert "2 partial fills" in out and "+$5.00" in out


def test_order_alert_detects_stop_loss():
    upd = {"order": {"coin": "ETH", "side": "A", "origSz": "2", "oid": 5}, "status": "triggered"}
    out = fmt.fmt_order_alert("main", upd, {"orderType": "Stop Market", "triggerPx": "1900"})
    assert "Stop loss triggered" in out and "1,900" in out


def test_html_is_escaped():
    out = fmt.fmt_pnl("<b>x</b>", state())
    assert "&lt;b&gt;x&lt;/b&gt;" in out


def test_fills_list():
    out = fmt.fmt_fills("main", [{"coin": "SOL", "dir": "Open Long", "sz": "1", "px": "150", "time": 0, "closedPnl": "0"}], ZoneInfo("UTC"))
    assert "SOL" in out and "Open Long" in out
