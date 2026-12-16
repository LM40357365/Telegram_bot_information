import datetime as dt
import json
from pathlib import Path

import pytest

from hlbot import kinetiq as kd
from hlbot import kinetiq_sources as kinetiq

FIXTURE = Path(__file__).parent / "fixtures" / "kinetiq_2026-12-01.json"
# Monday 1 Dec 2026, 9:00 in Manila
NOW = dt.datetime(2026, 12, 1, 1, 0, tzinfo=dt.timezone.utc)


def load():
    return json.loads(FIXTURE.read_text())


def test_week_is_last_seven_full_utc_days():
    w = kd.Week(NOW)
    assert w.start == dt.datetime(2026, 11, 24, tzinfo=dt.timezone.utc)
    assert w.end == dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    assert w.label == "24 Nov – 30 Nov 2026"
    assert w.has_date("2026-11-24") and w.has_date("2026-11-30")
    assert not w.has_date("2026-11-23") and not w.has_date("2026-12-01")


def test_digest_numbers_from_live_snapshot():
    # Snapshot of kinetiq.xyz/kntq data taken 1 Dec 2026 (trimmed).
    text = kd.build(load(), NOW)
    assert "Week of 24 Nov – 30 Nov 2026" in text
    assert "Price $0.2988 (+73.8% in 7 days)" in text
    assert "Market cap $95.55M · FDV $298.84M" in text
    # Matches the KNTQ page: 5.47M burned, 0.55% of total supply
    assert "Total burned: 5.47M KNTQ ($1.63M)\n  = 0.55% of total supply (1B) · 1.71% of circulating (319.74M)" in text
    # Burns 24-30 Nov: main buyback wallet + second wallet + Elysium token burns
    # This week vs last week (17-23 Nov: 370.23K + 14.54K + 1K = 385.77K)
    assert "This week: 346.17K KNTQ ($103.45K), down 10.3% vs last week (385.77K)" in text
    assert "= 0.035% of total supply · 0.108% of circulating" in text
    assert "Daily average 49.45K · biggest day 25 Nov (67.16K) · burns on 7 of 7 days" in text
    assert "Total burned grew 6.8% this week" in text
    assert "about 18.00M KNTQ a year, 5.6% of circulating supply" in text
    # Burns come first, with each source as named on the KNTQ page
    assert text.index("🔥 KNTQ burned") < text.index("📈 KNTQ market")
    assert "– Kinetiq buyback distributor: 1.66M (30.4%)\n" in text
    assert "– Kinetiq buybacks: 1.65M (30.2%) · 289.78K vs 370.23K" in text
    assert "– KNTQ deployer: 1.28M (23.3%) · 55.40K vs 14.54K" in text
    assert "– sKNTQ vault: 850.99K (15.6%)" in text
    assert "– 2 smaller sources: 2.27K" in text
    assert ("Kinetiq buybacks on HyperCore: 289.98K KNTQ for $54.85K (avg $0.1892), "
            "down 21.7% vs last week (370.49K)") in text
    assert "Elysium sequencer fees: 1.75K HYPE earned, 168.86K KNTQ bought for $33.11K" in text
    # Montra's 1 Dec buy is outside the week; Ascend bought before it
    assert "Montra: 210.95K KNTQ ($42.37K), 240.02K locked" in text
    assert "Markets.xyz: 3.74K KNTQ ($714), 3.74K burned" in text
    this_week = text.split("• Elysium apps:")[1].split("• App pledges")[0]
    assert "Ascend" not in this_week
    assert "2 of 5 pledged apps bought this week ($665.82K spent on KNTQ all time)" in text
    assert "– Ascend (80%): 182.82K KNTQ ($145.71K), last buy 19 Nov" in text
    assert "• Pledged, no buys yet (2): Banana Gun 40%, Oxley 25%" in text
    assert "Staked: 58.95M KNTQ, 18.4% of circulating (-0.4% over the week)" in text
    assert "TVL $635.66M, 9.20M HYPE (-1.0% HYPE over the week)" in text
    assert "Staking APY 2.04%" in text
    assert "Fees $261.64K" in text
    assert len(text) < 4000


def test_failed_source_only_blanks_its_section():
    data = load()
    data["khype"] = RuntimeError("down")
    data["fees"] = RuntimeError("down")
    data["revenue"] = RuntimeError("down")
    text = kd.build(data, NOW)
    assert "kHYPE" not in text and "Fees" not in text
    assert "This week: 346.17K KNTQ" in text
    assert "Unavailable this run: fees, khype, revenue" in text


def test_news_and_roadmap():
    data = load()
    utc = dt.timezone.utc
    data["blog"] = [
        {"title": "KIP-6: Expand buybacks", "summary": "Governance proposal", "url": "https://kinetiq.xyz/blog/kip-6",
         "published": dt.datetime(2026, 11, 27, 10, tzinfo=utc)},
        {"title": "Old post", "summary": "", "url": "https://kinetiq.xyz/blog/old",
         "published": dt.datetime(2026, 11, 9, tzinfo=utc)},
    ]
    data["announcements"] = [{"text": "Week 1 recap\nmore", "url": "https://t.me/kinetiq_announcements/400",
                              "published": dt.datetime(2026, 11, 25, tzinfo=utc)}]
    text = kd.build(data, NOW)
    assert "25 Nov Announcement: Week 1 recap" in text
    assert "27 Nov Blog: KIP-6: Expand buybacks\n  https://kinetiq.xyz/blog/kip-6" in text
    assert "Old post" not in text
    roadmap = text.split("🗺 Roadmap & governance")[1]
    assert "KIP-6" in roadmap and "Week 1 recap" not in roadmap


def test_no_news_shows_latest_post():
    data = load()
    data["blog"] = [{"title": "Elysium public mainnet", "summary": "", "url": "https://kinetiq.xyz/blog/x",
                     "published": dt.datetime(2026, 11, 9, tzinfo=dt.timezone.utc)}]
    data["announcements"] = []
    text = kd.build(data, NOW)
    assert "No new blog posts or announcements this week" in text
    assert "Latest post (9 Nov): Elysium public mainnet" in text


def test_parse_blog():
    index = '<a href="/blog/kip-5-buybacks">x</a><a href="/blog/kip-5-buybacks">y</a><a href="/blog/elysium">z</a>'
    assert kinetiq.parse_blog_index(index) == ["kip-5-buybacks", "elysium"]
    page = ('<meta property="og:title" content="Kinetiq launches Elysium &amp; more | Blog"/>'
            '<meta property="og:description" content="Desc"/>'
            '<meta property="article:published_time" content="2026-11-09T09:49:22.671Z"/>')
    post = kinetiq.parse_blog_post("elysium", page)
    assert post["title"] == "Kinetiq launches Elysium & more"
    assert post["published"] == dt.datetime(2026, 11, 9, 9, 49, 22, 671000, tzinfo=dt.timezone.utc)
    assert post["url"] == "https://kinetiq.xyz/blog/elysium"


def test_parse_telegram_channel():
    page = '''
    <div class="tgme_widget_message" data-post="kinetiq_announcements/321">
      <div class="tgme_widget_message_text js-message_text" dir="auto">Testnet for Elysium is now live.<br/>Details &amp; docs</div>
      <a class="tgme_widget_message_date"><time datetime="2026-11-20T13:48:00+00:00" class="time">13:48</time></a>
    </div>
    <div class="tgme_widget_message" data-post="kinetiq_announcements/322">
      <div class="tgme_widget_message_text js-message_text" dir="auto">Week 45 recap</div>
      <a class="tgme_widget_message_date"><time datetime="2026-11-27T20:55:00+00:00" class="time">20:55</time></a>
    </div>'''
    posts = kinetiq.parse_telegram_channel(page)
    assert [p["url"] for p in posts] == ["https://t.me/kinetiq_announcements/322",
                                         "https://t.me/kinetiq_announcements/321"]
    assert posts[1]["text"] == "Testnet for Elysium is now live.\nDetails & docs"


def test_digest_schedule_config(monkeypatch):
    from hlbot.config import Config, parse_weekly

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.delenv("KINETIQ_DIGEST", raising=False)
    monkeypatch.delenv("KINETIQ_DIGEST_TZ", raising=False)
    cfg = Config.from_env()
    assert parse_weekly(cfg.kinetiq_digest)[0] == 0 and cfg.kinetiq_digest == "mon 09:00"
    assert cfg.kinetiq_tz.key == "Europe/Amsterdam"
    monkeypatch.setenv("KINETIQ_DIGEST", "off")
    assert parse_weekly(Config.from_env().kinetiq_digest) is None


def test_burns_say_so_when_kinetiq_is_down():
    data = load()
    data["supply"] = RuntimeError("down")
    data["burn_sources"] = RuntimeError("down")
    text = kd.build(data, NOW)
    assert "🔥 KNTQ burned\n• Burn data unavailable this run (kinetiq.xyz did not respond)" in text


def test_versus():
    assert kd.versus(110, 100) == "up 10.0% vs last week (100)"
    assert kd.versus(90, 100) == "down 10.0% vs last week (100)"
    assert kd.versus(100, 100) == "flat vs last week (100)"
    assert kd.versus(5, 0) == "nothing the week before"


def _app(title, share, days=(), totals=None, **kw):
    return {"kind": "project", "title": title, "slug": title.lower(), "share": share,
            "days": list(days), "totals": totals, **kw}


def test_ecosystem_pledges_from_live_api_shape():
    # Shape of kinetiq.xyz/api/kntq-data/ecosystem-buybacks on 16 Dec 2026 (trimmed)
    now = dt.datetime(2026, 12, 15, 8, tzinfo=dt.timezone.utc)
    zero = {"burnedKntqAmount": 0, "kntqAmount": 0, "lastTime": None, "lockedKntqAmount": 0, "usdValue": 0}
    eco = {"projects": [
        _app("Banana Gun", 40, totals=zero),
        _app("cove", 20, totals=zero),
        _app("Elysium name service", 50, totals=zero),
        _app("Markets.xyz", 100, days=[{"burnedKntqAmount": 418.47, "kntqAmount": 418.77, "lockedKntqAmount": 0,
                                        "time": 1797379200000 - 3 * kd.DAY_MS, "usdValue": 70.6}],
             totals={"burnedKntqAmount": 163752.7, "kntqAmount": 292570.04, "lastTime": 1797379200000,
                     "lockedKntqAmount": 0, "usdValue": 52711.33}),
        _app("Oku", 30, totals=zero),
        _app("Oxley", 25, totals=None),
        _app("Ascend", 80, burnShare=60, days=[{"kntqAmount": 182815.65, "time": 1794960000000, "usdValue": 39983.45}],
             totals={"burnedKntqAmount": 0, "kntqAmount": 514349.59, "lastTime": 1794960000000,
                     "lockedKntqAmount": 0, "usdValue": 145705.44}),
        _app("Montra", 70, totals={"burnedKntqAmount": 0, "kntqAmount": 3698814.89, "lastTime": 1797379200000,
                                   "lockedKntqAmount": 4928388.06, "usdValue": 800470.22}),
        _app("Dawn", 40, totals=zero),
        _app("Nest", 70, totals=None, isUnconfirmed=True),
        {"kind": "sequencer", "title": "", "slug": "elysium-sequencer", "share": None, "days": [],
         "totals": {"kntqAmount": 1704587.67, "usdValue": 328260.49}},
    ]}
    lines = "\n".join(kd.ecosystem_lines(eco, kd.Week(now)))
    assert "• Elysium apps: 1 of 10 pledged apps bought this week ($1.33M spent on KNTQ all time)" in lines
    assert "   – Markets.xyz: 419 KNTQ ($70.60), 418 burned" in lines
    pledges = lines.split("• App pledges")[1].split("• Pledged, no buys yet")[0].strip().splitlines()
    assert pledges[1:] == [
        "   – Montra (70%): 3.70M KNTQ ($800.47K), 4.93M locked",
        "   – Ascend (80%): 514.35K KNTQ ($145.71K), last buy 18 Nov",
        "   – Markets.xyz (100%): 292.57K KNTQ ($52.71K), 163.75K burned",
    ]
    assert ("• Pledged, no buys yet (7): Nest 70% unconfirmed, Elysium name service 50%, "
            "Banana Gun 40%, Dawn 40%, Oku 30%, Oxley 25%, cove 20%") in lines
