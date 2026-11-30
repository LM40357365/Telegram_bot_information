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


async def test_partial_fills_are_batched(db, sink):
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
    await asyncio.sleep(0.05)
    assert sink.messages == []


async def test_order_updates(db, sink):
    r = AlertRouter(db, sink)
    r.update_order_cache(ADDR, [{"oid": 9, "orderType": "Take Profit Market", "triggerPx": "120", "children": []}])
    upd = lambda status: {"order": {"coin": "BTC", "side": "A", "oid": 9, "origSz": "1"}, "status": status}
    await r.on_order_updates(ADDR, [upd("open"), upd("filled"), upd("triggered"), upd("triggered")])
    assert len(sink.messages) == 1 and "Take profit triggered" in sink.messages[0]
    await r.on_order_updates(ADDR, [upd("rejected")])
    assert "rejected" in sink.messages[-1]


async def test_funding_threshold_and_liquidation(db, sink):
    r = AlertRouter(db, sink)
    await r.on_user_event(ADDR, {"funding": {"coin": "BTC", "usdc": "-0.2", "szi": "1", "fundingRate": "0.0001", "time": 1}})
    assert sink.messages == []  # below funding_min of $1
    await r.on_user_event(ADDR, {"funding": {"coin": "BTC", "usdc": "-3", "szi": "1", "fundingRate": "0.0001", "time": 2}})
    assert "paid" in sink.messages[-1]
    db.set("liq", False)
    await r.on_user_event(ADDR, {"liquidation": {"lid": 1, "liquidated_ntl_pos": "1000", "liquidated_account_value": "50"}})
    assert "LIQUIDATION" in sink.messages[-1]
