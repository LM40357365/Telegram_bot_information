from conftest import ADDR, position, state

from hlbot.alerts import AlertRouter
from hlbot.monitor import Monitor, liq_level, pnl_bucket


def test_liq_levels_with_hysteresis():
    assert liq_level(20, 10, 0).alert is None
    d = liq_level(9, 10, 0)
    assert (d.level, d.alert) == (1, "warn")
    assert liq_level(11, 10, 1).alert is None  # inside the band
    d = liq_level(4, 10, 1)
    assert (d.level, d.alert) == (2, "critical")
    assert liq_level(5.5, 10, 2).level == 2
    d = liq_level(13, 10, 2)
    assert (d.level, d.alert) == (0, "recovered")


def test_pnl_bucket_hysteresis():
    assert pnl_bucket(520, 500, None) == 1
    assert pnl_bucket(480, 500, 1) == 1  # within 10% of the boundary
    assert pnl_bucket(400, 500, 1) == 0
    assert pnl_bucket(-600, 500, 0) == -1
    assert pnl_bucket(1200, 500, -1) == 2


class FakeHL:
    def __init__(self):
        self.state = state()
        self.mids = {"BTC": "100"}

    async def all_mids(self):
        return self.mids

    async def user_state(self, a):
        return self.state

    async def frontend_open_orders(self, a):
        return []


async def test_monitor_flow(db, sink):
    db.set("pnl", True)
    hl = FakeHL()
    m = Monitor(db, hl, AlertRouter(db, sink), sink, 30)
    hl.state = state(position(liq="50", upnl="100", roe="0.05"))
    await m.check_all()
    assert sink.messages == []  # first sight: just record

    hl.mids = {"BTC": "54"}
    hl.state = state(position(liq="50", upnl="-600", roe="-0.6"))
    await m.check_all()
    assert any("from liquidation" in s for s in sink.messages)
    assert any("crossed -$500" in s for s in sink.messages)
    n = len(sink.messages)
    await m.check_all()
    assert len(sink.messages) == n  # no repeats

    hl.state = state()  # position closed
    await m.check_all()
    assert db.state_keys(f"liq:{ADDR}:") == [] and db.state_keys(f"pnl:{ADDR}:") == []
