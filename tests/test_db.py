from conftest import ADDR


def test_env_wallet_and_settings(db):
    assert db.wallets() == [(ADDR, "main")]
    assert db.get("liq_pct") == 10.0
    db.set("liq_pct", 7.5)
    db.set("funding", False)
    assert db.get("liq_pct") == 7.5
    assert db.get("funding") is False


def test_dedup(db):
    assert db.mark_sent("x") is True
    assert db.mark_sent("x") is False


def test_add_remove_wallet(db):
    other = "0x" + "cd" * 20
    db.add_wallet(other, "sub")
    db.set_state(f"liq:{other}:ETH", {"level": 1})
    assert db.remove_wallet("sub") == other
    assert db.get_state(f"liq:{other}:ETH") is None
    assert db.remove_wallet("nope") is None
