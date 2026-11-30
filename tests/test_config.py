import pytest

from hlbot.config import ConfigError, parse_hhmm, parse_wallets

A = "0x" + "1" * 40
B = "0x" + "2" * 40


def test_parse_wallets_labels_and_lowercase():
    assert parse_wallets(f"main={A.upper().replace('0X', '0x')}, {B}") == [(A, "main"), (B, "wallet2")]


def test_parse_wallets_rejects_private_key():
    with pytest.raises(ConfigError, match="PRIVATE KEY"):
        parse_wallets("0x" + "a" * 64)


def test_parse_wallets_rejects_garbage():
    with pytest.raises(ConfigError):
        parse_wallets("main=0x123")


def test_parse_hhmm():
    assert parse_hhmm("08:30").hour == 8
    assert parse_hhmm("off") is None
    with pytest.raises(ConfigError):
        parse_hhmm("25:00")


def test_parse_weekly():
    from hlbot.config import parse_weekly

    day, at = parse_weekly("Mon 08:00")
    assert day == 0 and at.hour == 8
    assert parse_weekly("sunday 20:30")[0] == 6
    assert parse_weekly("off") is None
    with pytest.raises(ConfigError):
        parse_weekly("someday 08:00")
