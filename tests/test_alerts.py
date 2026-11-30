import asyncio

from conftest import ADDR

from hlbot.alerts import AlertRouter


def fill(tid, oid=1, sz="1", px="100", pnl="0"):
    return {"coin": "BTC", "side": "B", "dir": "Open Long", "sz": sz, "px": px, "closedPnl": pnl,
            "fee": "0.01", "oid": oid, "tid": tid, "time": tid}


async def test_snapshot_is_silent_and_deduped(db, sink):
    r = AlertRouter(db, sink, fill_batch_seconds=0.01)
    await r.on_fills(ADDR, [fill(1)], is_snapshot=True)
    await r.on_fills(ADDR, [fill(1)], is_snapshot=False)  # replay after reconnect
    await asyncio.sleep(0.05)
    assert sink.messages == []


def filled(oid, orig="2"):
    return {"order": {"coin": "BTC", "side": "B", "oid": oid, "origSz": orig, "sz": "0"}, "status": "filled"}


async def test_only_complete_orders_alert(db, sink):
    r = AlertRouter(db, sink, fill_batch_seconds=0.02)
    await r.on_fills(ADDR, [fill(1, oid=1)], False)
    await asyncio.sleep(0.1)
    assert sink.messages == []  # partial fill: quiet
    await r.on_fills(ADDR, [fill(2, oid=1)], False)
    await r.on_order_updates(ADDR, [filled(1)])
    await asyncio.sleep(0.1)
    assert len(sink.messages) == 1 and "2 partial fills" in sink.messages[0]
    # an order that never completes produces nothing
    await r.on_fills(ADDR, [fill(3, oid=7)], False)
    await asyncio.sleep(0.1)
    assert len(sink.messages) == 1


async def test_filled_status_before_fills(db, sink):
    r = AlertRouter(db, sink, fill_batch_seconds=0.02)
    await r.on_order_updates(ADDR, [filled(5, orig="1")])
    await asyncio.sleep(0.01)
    await r.on_fills(ADDR, [fill(10, oid=5)], False)
    await asyncio.sleep(0.15)
    assert len(sink.messages) == 1 and "Filled" in sink.messages[0]


async def test_liquidation_fill_is_immediate(db, sink):
    r = AlertRouter(db, sink, fill_batch_seconds=0.01)
    x = fill(1, oid=3)
    x["liquidation"] = {"method": "market"}
    await r.on_fills(ADDR, [x], False)
    await asyncio.sleep(0.05)
    assert "LIQUIDATION" in sink.messages[0]


async def test_partial_fills_setting(db, sink):
    db.set("partial_fills", True)
    r = AlertRouter(db, sink, fill_batch_seconds=0.05)
    await r.on_fills(ADDR, [fill(1)], False)
    await r.on_fills(ADDR, [fill(2), fill(3, oid=2)], False)
    await asyncio.sleep(0.15)
    assert len(sink.messages) == 2
    assert any("2 partial fills" in m for m in sink.messages)


async def test_fills_can_be_disabled(db, sink):
    db.set("fills", False)
    r = AlertRouter(db, sink, fill_batch_seconds=0.01)
    await r.on_fills(ADDR, [fill(1)], False)
    await r.on_order_updates(ADDR, [filled(1)])
    await asyncio.sleep(0.05)
    assert sink.messages == []


async def test_order_updates_off_by_default(db, sink):
    r = AlertRouter(db, sink)
    await r.on_order_updates(ADDR, [{"order": {"coin": "BTC", "oid": 1}, "status": "canceled"}])
    assert sink.messages == []


async def test_order_updates(db, sink):
    db.set("orders", True)
    r = AlertRouter(db, sink)
    r.update_order_cache(ADDR, [{"oid": 9, "orderType": "Take Profit Market", "triggerPx": "120", "children": []}])
    upd = lambda status: {"order": {"coin": "BTC", "side": "A", "oid": 9, "origSz": "1"}, "status": status}
    await r.on_order_updates(ADDR, [upd("open"), upd("triggered"), upd("triggered")])
    assert len(sink.messages) == 1 and "Take profit triggered" in sink.messages[0]
    await r.on_order_updates(ADDR, [upd("rejected")])
    assert "rejected" in sink.messages[-1]


async def test_funding_threshold_and_liquidation(db, sink):
    db.set("funding", True)
    r = AlertRouter(db, sink)
    await r.on_user_event(ADDR, {"funding": {"coin": "BTC", "usdc": "-0.2", "szi": "1", "fundingRate": "0.0001", "time": 1}})
    assert sink.messages == []  # below funding_min of $1
    await r.on_user_event(ADDR, {"funding": {"coin": "BTC", "usdc": "-3", "szi": "1", "fundingRate": "0.0001", "time": 2}})
    assert "paid" in sink.messages[-1]
    db.set("liq", False)
    await r.on_user_event(ADDR, {"liquidation": {"lid": 1, "liquidated_ntl_pos": "1000", "liquidated_account_value": "50"}})
    assert "LIQUIDATION" in sink.messages[-1]
