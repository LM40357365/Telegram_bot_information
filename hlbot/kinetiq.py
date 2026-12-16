"""Weekly Kinetiq (KNTQ / kHYPE) digest.

Covers the last 7 full UTC days: KNTQ market data, burns and buybacks
(protocol, Elysium sequencer, ecosystem apps), sKNTQ staking, kHYPE, fees and
revenue, plus new blog posts and announcements. Each section is built on its
own, so one source being down only blanks that section.

Sent on the KINETIQ_DIGEST schedule (default "mon 09:00") in
KINETIQ_DIGEST_TZ (default Europe/Amsterdam), and on demand with /kntq.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any, Callable

from . import kinetiq_sources

log = logging.getLogger(__name__)

TOTAL_SUPPLY = 1_000_000_000
DAY_MS = 86_400_000
ROADMAP_WORDS = re.compile(
    r"\b(KIP-?\d+|roadmap|proposal|governance|vote|launch(es|ed|ing)?|mainnet|testnet|"
    r"upcoming|coming soon|listed|listing|integration|partnership|unlock)\b", re.I)


# ---------- formatting ----------

def num(x: float, digits: int = 2) -> str:
    a = abs(x)
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= size:
            return f"{x / size:,.{digits}f}{suffix}"
    return f"{x:,.0f}" if a >= 100 else f"{x:,.{digits}f}"


def usd(x: float) -> str:
    return ("-$" if x < 0 else "$") + num(abs(x))


def pct(x: float) -> str:
    return f"{x:+.1f}%"


def short_date(d: dt.date) -> str:
    return f"{d.day} {d:%b}"


# ---------- week window ----------

class Week:
    """The 7 full UTC days before `now`'s UTC midnight."""

    def __init__(self, now: dt.datetime):
        now = now.astimezone(dt.timezone.utc)
        self.end = dt.datetime(now.year, now.month, now.day, tzinfo=dt.timezone.utc)
        self.start = self.end - dt.timedelta(days=7)
        self.start_ms = int(self.start.timestamp() * 1000)
        self.end_ms = int(self.end.timestamp() * 1000)
        self.now_ms = int(now.timestamp() * 1000)

    def earlier(self, weeks: int = 1) -> "Week":
        """The same 7-day window, `weeks` weeks before this one."""
        return Week(self.end - dt.timedelta(days=7 * weeks))

    def has_ms(self, ms: float) -> bool:
        return self.start_ms <= ms < self.end_ms

    def has_time(self, t: dt.datetime | None) -> bool:
        return t is not None and self.start <= t < self.end

    def has_date(self, iso: str) -> bool:
        return self.start.date().isoformat() <= iso < self.end.date().isoformat()

    @property
    def label(self) -> str:
        last = (self.end - dt.timedelta(days=1)).date()
        return f"{short_date(self.start.date())} – {short_date(last)} {last.year}"


def value_at(series: list[dict], ms: float) -> float | None:
    """Last value at or before `ms` in a [{timestamp, value}] series."""
    best = None
    for p in series:
        if p.get("timestamp") is not None and p["timestamp"] <= ms and p.get("value") is not None:
            if best is None or p["timestamp"] >= best["timestamp"]:
                best = p
    return float(best["value"]) if best else None


def change_over_week(series: list[dict], week: Week) -> tuple[float, float] | None:
    """(value at week end, % change over the week) from a daily series."""
    end = value_at(series, week.end_ms)
    start = value_at(series, week.start_ms)
    if end is None or not start:
        return None
    return end, (end / start - 1) * 100


# ---------- sections ----------

def _ok(data: dict, *keys: str) -> bool:
    return all(k in data and not isinstance(data[k], Exception) for k in keys)


def section_market(data: dict, week: Week) -> list[str]:
    price = float(data["price"])
    circ = float(data["supply"]["circulatingSupply"])
    lines = ["📈 KNTQ market"]
    move = ""
    if _ok(data, "price_history"):
        before = value_at(data["price_history"], week.now_ms - 7 * DAY_MS)
        if before:
            move = f" ({pct((price / before - 1) * 100)} in 7 days)"
    lines.append(f"• Price ${price:,.4f}{move}")
    lines.append(f"• Market cap {usd(price * circ)} · FDV {usd(price * TOTAL_SUPPLY)}")
    if _ok(data, "volume"):
        lines.append(f"• 24h volume {usd(float(data['volume']['volume']))}")
    return lines


def _burned_in_week(burn_sources: dict, week: Week) -> float:
    return sum(d["kntqAmount"] for s in burn_sources.get("sources", [])
               for d in s.get("days", []) if week.has_ms(d["time"]))


def _burns_by_day(burn_sources: dict, week: Week) -> dict[int, float]:
    days: dict[int, float] = {}
    for s in burn_sources.get("sources", []):
        for d in s.get("days", []):
            if week.has_ms(d["time"]):
                days[d["time"]] = days.get(d["time"], 0.0) + d["kntqAmount"]
    return days


def versus(now: float, before: float) -> str:
    """'up 12.3% vs last week (1.2K)' style comparison."""
    if before <= 0:
        return "nothing the week before" if now > 0 else "same as the week before"
    change = (now / before - 1) * 100
    word = "up" if change > 0.05 else "down" if change < -0.05 else "flat"
    return f"{word} {abs(change):.1f}% vs last week ({num(before)})" if word != "flat" \
        else f"flat vs last week ({num(before)})"


# Names the kinetiq.xyz/kntq page shows for the burning addresses.
BURNERS = {
    "0xbcd4071d023bf2aae484d724c130b5af6f0ca0d2": "Kinetiq buyback distributor",
    "0x51172933b60847085e2a959e860e2ec9e240ac09": "KNTQ deployer",
    "0xaa3b7392052d62928cc87701e3ca6fb6630bb6e2": "Kinetiq buybacks",
    "0x696238e0ca31c94e24ca4cbe7921754e172e4d0f": "sKNTQ vault",
}


def burner_name(source: dict) -> str:
    burner = source.get("burner") or {}
    if burner.get("type") == "token-info":
        return "Token info payments"
    address = (burner.get("address") or "").lower()
    if address in BURNERS:
        return BURNERS[address]
    return f"{address[:6]}…{address[-4:]}" if address else "Other"


def section_burned(data: dict, week: Week) -> list[str]:
    lines = ["🔥 KNTQ burned"]
    price = float(data["price"]) if _ok(data, "price") else None
    worth = (lambda k: f" ({usd(k * price)})" if price else "")  # noqa: E731
    sources = data["burn_sources"].get("sources", []) if _ok(data, "burn_sources") else []

    burned = float(data["supply"]["amountBurned"]) if _ok(data, "supply") else None
    if burned is None and sources:
        burned = sum(float(s.get("kntqAmount") or 0) for s in sources)
    if burned is None:
        return lines + ["• Burn data unavailable this run (kinetiq.xyz did not respond)"]
    lines.append(f"• Total burned: {num(burned)} KNTQ{worth(burned)}")
    line = f"  = {burned / TOTAL_SUPPLY * 100:.2f}% of total supply (1B)"
    if _ok(data, "supply") and float(data["supply"].get("circulatingSupply") or 0):
        circ_all = float(data["supply"]["circulatingSupply"])
        line += f" · {burned / circ_all * 100:.2f}% of circulating ({num(circ_all)})"
    lines.append(line)
    if not sources:
        return lines

    circ = float(data["supply"].get("circulatingSupply") or 0) if _ok(data, "supply") else 0.0
    bs = data["burn_sources"]
    week_burn = _burned_in_week(bs, week)
    last_week = _burned_in_week(bs, week.earlier())
    lines.append(f"• This week: {num(week_burn)} KNTQ{worth(week_burn)}, {versus(week_burn, last_week)}")
    share = f"  = {week_burn / TOTAL_SUPPLY * 100:.3f}% of total supply"
    if circ:
        share += f" · {week_burn / circ * 100:.3f}% of circulating"
    lines.append(share)
    days = _burns_by_day(bs, week)
    if days:
        top_ms, top = max(days.items(), key=lambda kv: kv[1])
        top_day = dt.datetime.fromtimestamp(top_ms / 1000, dt.timezone.utc).date()
        lines.append(f"  Daily average {num(week_burn / 7)} · biggest day {short_date(top_day)} "
                     f"({num(top)}) · burns on {len(days)} of 7 days")
    month = [_burned_in_week(bs, week.earlier(n)) for n in range(4)]
    lines.append(f"• Last 4 weeks: {num(sum(month))} KNTQ, average {num(sum(month) / 4)} a week "
                 f"(oldest to newest: {' → '.join(num(m) for m in reversed(month))})")
    if burned > week_burn:
        lines.append(f"• Total burned grew {week_burn / (burned - week_burn) * 100:.1f}% this week")
    if circ and week_burn:
        yearly = week_burn * 52
        lines.append(f"• At this week's pace: about {num(yearly)} KNTQ a year, "
                     f"{yearly / circ * 100:.1f}% of circulating supply")

    rows = []
    for s in sources:
        total = float(s.get("kntqAmount") or 0)
        if total < 1:
            continue
        wk = sum(d["kntqAmount"] for d in s.get("days", []) if week.has_ms(d["time"]))
        prev = sum(d["kntqAmount"] for d in s.get("days", []) if week.earlier().has_ms(d["time"]))
        rows.append((total, burner_name(s), wk, prev))
    rows.sort(reverse=True)
    lines.append("• By source (all time, share · this week vs last week):")
    shown = rows[:6]
    for total, name, wk, prev in shown:
        share = total / burned * 100 if burned else 0
        weekly = f" · {num(wk)} vs {num(prev)}" if wk >= 1 or prev >= 1 else ""
        lines.append(f"   – {name}: {num(total)} ({share:.1f}%){weekly}")
    rest = rows[len(shown):]
    if rest:
        lines.append(f"   – {len(rest)} smaller sources: {num(sum(r[0] for r in rest))}")
    return lines


def section_burns(data: dict, week: Week) -> list[str]:
    lines = ["💸 Buybacks"]
    if _ok(data, "buyback_fills"):
        items = [f for f in data["buyback_fills"].get("items", []) if f.get("side") == "B"]
        fills = [f for f in items if week.has_ms(f["time"])]
        bought = sum(float(f["sz"]) for f in fills)
        spent = sum(float(f["sz"]) * float(f["px"]) for f in fills)
        before = sum(float(f["sz"]) for f in items if week.earlier().has_ms(f["time"]))
        if bought:
            lines.append(f"• Kinetiq buybacks on HyperCore: {num(bought)} KNTQ for {usd(spent)} "
                         f"(avg ${spent / bought:,.4f}), {versus(bought, before)}")
        else:
            lines.append("• Kinetiq buybacks on HyperCore: none this week")

    if _ok(data, "elysium"):
        days = [d for d in data["elysium"].get("daily", []) if week.has_date(d.get("date", ""))]
        bought = sum(float(d.get("kntq_bought") or 0) for d in days)
        burned = sum(float(d.get("kntq_burned") or 0) for d in days)
        spent = sum(float(d.get("usd_spent") or 0) for d in days)
        fees = sum(float(d.get("received") or 0) for d in days)
        lines.append(f"   – from Elysium sequencer fees: {num(fees)} HYPE earned, "
                     f"{num(bought)} KNTQ bought for {usd(spent)}, {num(burned)} burned")

    if _ok(data, "ecosystem"):
        lines += ecosystem_lines(data["ecosystem"], week)
    return lines


def _app_totals(p: dict) -> tuple[float, float, float, float, int | None]:
    """All-time (KNTQ, USD, burned, locked, last buy ms) for one ecosystem app.

    Uses the API's `totals` when present, else adds up the daily rows.
    """
    t = p.get("totals") or {}
    days = p.get("days") or []

    def pick(key: str) -> float:
        if t.get(key) is not None:
            return float(t[key])
        return float(sum(d.get(key) or 0 for d in days))

    last = t.get("lastTime")
    if last is None:
        times = [d["time"] for d in days if (d.get("kntqAmount") or 0) > 0]
        last = max(times) if times else None
    return (pick("kntqAmount"), pick("usdValue"), pick("burnedKntqAmount"),
            pick("lockedKntqAmount"), last)


def _pledge(p: dict) -> str:
    share = p.get("share")
    label = f"{share:g}%" if isinstance(share, (int, float)) else "pledged"
    return label + (" unconfirmed" if p.get("isUnconfirmed") else "")


def ecosystem_lines(eco: dict, week: Week) -> list[str]:
    """Elysium apps that pledged revenue to KNTQ: who bought this week, every
    app's pledge and all-time buys, and which pledges have not started."""
    active, total_usd, rows, waiting = [], 0.0, [], []
    apps = [p for p in eco.get("projects", []) if p.get("kind") != "sequencer"]
    for p in eco.get("projects", []):
        total_usd += float((p.get("totals") or {}).get("usdValue") or 0)
    for p in apps:
        title = p.get("title") or p.get("slug") or "?"
        wk = [d for d in p.get("days", []) if week.has_ms(d["time"])]
        k = sum(d.get("kntqAmount") or 0 for d in wk)
        if k:
            b = sum(d.get("burnedKntqAmount") or 0 for d in wk)
            lk = sum(d.get("lockedKntqAmount") or 0 for d in wk)
            u = sum(d.get("usdValue") or 0 for d in wk)
            extra = [x for x in (f"{num(b)} burned" if b else "",
                                 f"{num(lk)} locked" if lk else "") if x]
            active.append((u, f"   – {title}: {num(k)} KNTQ ({usd(u)})"
                              + (f", {', '.join(extra)}" if extra else "")))
        kntq, spent, burned, locked, last = _app_totals(p)
        if kntq < 1 and spent < 1:
            waiting.append((float(p.get("share") or 0), f"{title} {_pledge(p)}"))
            continue
        extra = [x for x in (f"{num(burned)} burned" if burned >= 1 else "",
                             f"{num(locked)} locked" if locked >= 1 else "") if x]
        if last is not None and last < week.start_ms:
            day = dt.datetime.fromtimestamp(last / 1000, dt.timezone.utc).date()
            extra.append(f"last buy {short_date(day)}")
        rows.append((spent, f"   – {title} ({_pledge(p)}): {num(kntq)} KNTQ ({usd(spent)})"
                            + (f", {', '.join(extra)}" if extra else "")))

    lines = [(f"• Elysium apps: {len(active)} of {len(apps)} pledged apps bought this week "
              f"({usd(total_usd)} spent on KNTQ all time)")]
    lines += [line for _, line in sorted(active, reverse=True)]
    if rows:
        lines.append("• App pledges (share of revenue for KNTQ · bought all time):")
        lines += [line for _, line in sorted(rows, reverse=True)]
    if waiting:
        waiting.sort(key=lambda w: (-w[0], w[1].lower()))
        lines.append(f"• Pledged, no buys yet ({len(waiting)}): "
                     + ", ".join(name for _, name in waiting))
    return lines


def section_staking(data: dict, week: Week) -> list[str]:
    lines = ["🔒 sKNTQ staking"]
    staked = float(data["skntq_locked"]["totalLocked"])
    circ = float(data["skntq_locked"].get("circulatingSupplyOfUnderlying") or 0)
    share = f", {staked / circ * 100:.1f}% of circulating" if circ else ""
    move = ""
    if _ok(data, "skntq_locked_history"):
        ch = change_over_week(data["skntq_locked_history"], week)
        if ch:
            move = f" ({pct(ch[1])} over the week)"
    lines.append(f"• Staked: {num(staked)} KNTQ{share}{move}")
    if _ok(data, "skntq_share_price_history"):
        ch = change_over_week(data["skntq_share_price_history"], week)
        if ch:
            lines.append(f"• sKNTQ share price {ch[0]:.4f} ({pct(ch[1])} over the week)")
    return lines


def section_khype(data: dict, week: Week) -> list[str]:
    k = data["khype"]
    lines = ["💧 kHYPE (liquid staked HYPE)"]
    move = ""
    if _ok(data, "khype_locked_history"):
        ch = change_over_week(data["khype_locked_history"], week)
        if ch:
            move = f" ({pct(ch[1])} HYPE over the week)"
    lines.append(f"• TVL {usd(float(k['tvl']))}, {num(float(k['tvl_hype']))} HYPE{move}")
    lines.append(f"• Holders: {int(k['holders_count']):,}")
    if _ok(data, "khype_apy_history") and data["khype_apy_history"]:
        apy = data["khype_apy_history"][-1].get("value")
        if apy:
            lines.append(f"• Staking APY {apy * 100:.2f}%")
    return lines


def section_fees(data: dict, week: Week) -> list[str]:
    lines = ["💰 Fees & revenue (DefiLlama, last 7 days)"]
    for key, label in (("fees", "Fees"), ("revenue", "Revenue")):
        if _ok(data, key) and data[key].get("total7d") is not None:
            d = data[key]
            line = f"• {label} {usd(float(d['total7d']))}"
            if d.get("total30d"):
                line += f" · 30d {usd(float(d['total30d']))}"
            lines.append(line)
    return lines if len(lines) > 1 else []


def _first_line(text: str, limit: int = 140) -> str:
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def news_items(data: dict, week: Week) -> list[dict]:
    items = []
    if _ok(data, "blog"):
        for p in data["blog"]:
            if week.has_time(p["published"]):
                items.append({"when": p["published"], "kind": "Blog", "title": p["title"],
                              "detail": p.get("summary", ""), "url": p["url"]})
    if _ok(data, "announcements"):
        for p in data["announcements"]:
            if week.has_time(p["published"]) and p["text"]:
                items.append({"when": p["published"], "kind": "Announcement",
                              "title": _first_line(p["text"]), "detail": p["text"], "url": p["url"]})
    items.sort(key=lambda i: i["when"])
    return items


def section_news(data: dict, week: Week, items: list[dict]) -> list[str]:
    lines = ["📰 News & progress"]
    if not _ok(data, "blog") and not _ok(data, "announcements"):
        return lines + ["• Blog and announcements could not be reached this week"]
    for i in items[:8]:
        lines.append(f"• {short_date(i['when'].date())} {i['kind']}: {i['title']}\n  {i['url']}")
    if not items:
        lines.append("• No new blog posts or announcements this week")
        latest = data["blog"][0] if _ok(data, "blog") and data["blog"] else None
        if latest and latest["published"]:
            lines.append(f"  Latest post ({short_date(latest['published'].date())}): "
                         f"{latest['title']}\n  {latest['url']}")
    return lines


def section_roadmap(items: list[dict]) -> list[str]:
    lines = ["🗺 Roadmap & governance"]
    hits = [i for i in items if ROADMAP_WORDS.search(i["title"] + " " + i["detail"])]
    for i in hits[:5]:
        lines.append(f"• {i['title']}")
    if not hits:
        lines.append("• No new proposals, launches or roadmap news this week")
    lines.append("  Proposals and launches: kinetiq.xyz/blog · Docs: kinetiq.xyz/docs")
    return lines


SECTIONS: list[tuple[tuple[str, ...], Callable[..., list[str]]]] = [
    ((), section_burned),
    (("price", "supply"), section_market),
    ((), section_burns),
    (("skntq_locked",), section_staking),
    (("khype",), section_khype),
    ((), section_fees),
]


def build(data: dict[str, Any], now: dt.datetime | None = None) -> str:
    week = Week(now or dt.datetime.now(dt.timezone.utc))
    parts = [f"🟢 Kinetiq weekly digest\nWeek of {week.label} (UTC)"]
    for needs, fn in SECTIONS:
        if not _ok(data, *needs):
            continue
        try:
            lines = fn(data, week)
        except Exception as exc:  # a changed API shape should only blank one section
            log.warning("Kinetiq digest section %s failed: %s", fn.__name__, exc)
            continue
        if len(lines) > 1:
            parts.append("\n".join(lines))
    try:
        items = news_items(data, week)
        parts.append("\n".join(section_news(data, week, items)))
        parts.append("\n".join(section_roadmap(items)))
    except Exception as exc:
        log.warning("Kinetiq digest news failed: %s", exc)
    failed = sorted(k for k, v in data.items() if isinstance(v, Exception))
    footer = "kinetiq.xyz/kntq · x.com/kinetiq_xyz"
    if failed:
        footer = f"Unavailable this run: {', '.join(failed)}\n" + footer
    parts.append(footer)
    return "\n\n".join(parts)


async def digest(now: dt.datetime | None = None) -> str:
    return build(await kinetiq_sources.snapshot(), now)

