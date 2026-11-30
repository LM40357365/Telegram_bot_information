import pytest

from hlbot.config import Config
from hlbot.db import Database

ADDR = "0x" + "ab" * 20


@pytest.fixture
def config():
    return Config(bot_token="t", chat_id=1, wallets=[(ADDR, "main")], db_path=":memory:")


@pytest.fixture
def db(config):
    return Database(":memory:", config)


class Sink:
    def __init__(self):
        self.messages = []

    async def __call__(self, text):
        self.messages.append(text)


@pytest.fixture
def sink():
    return Sink()


def position(coin="BTC", szi="1.0", entry="100", upnl="0", roe="0", liq="80", margin="10"):
    return {
        "type": "oneWay",
        "position": {
            "coin": coin,
            "szi": szi,
            "entryPx": entry,
            "unrealizedPnl": upnl,
            "returnOnEquity": roe,
            "liquidationPx": liq,
            "marginUsed": margin,
            "positionValue": "100",
            "leverage": {"type": "cross", "value": 10},
            "cumFunding": {"allTime": "1", "sinceOpen": "0.5", "sinceChange": "0.5"},
        },
    }


def state(*positions, account="1000"):
    return {
        "assetPositions": list(positions),
        "marginSummary": {"accountValue": account, "totalNtlPos": "500", "totalMarginUsed": "50"},
        "crossMaintenanceMarginUsed": "5",
        "withdrawable": "900",
    }
