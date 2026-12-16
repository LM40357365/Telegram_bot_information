"""Lighter (perp DEX, LIT token): weekly digest and abnormal-move alerts.

Data, all public and keyless:
- Lighter API (mainnet.zklighter.elliot.ai): daily volume, open interest,
  deposits and withdrawals; the treasury account (index 0) and its LIT
  buybacks on the LIT/USDC spot market (market 2049); LIT price.
- DefiLlama: TVL, fees, revenue and LIT market cap.

The weekly digest covers the last 7 full UTC days and compares each figure
with the week before. Alerts are checked every few hours and each one is sent
at most once per day.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import statistics
from typing import Any

import httpx

from .kinetiq import Week, num, pct, short_date, usd, versus

log = logging.getLogger(__name__)

API = "https://mainnet.zklighter.elliot.ai/api/v1"
LLAMA = "https://api.llama.fi"
TREASURY = 0
LIT_MARKET = 2049
LIT_TOTAL_SUPPLY = 1_000_000_000
DAY_MS = 86_400_000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; lighter-digest-bot/1.0)"}

# Alert thresholds
VOLUME_SPIKE = 2.0       # day volume vs 30-day median
VOLUME_DROP = 0.4
OUTFLOW_PCT = 3.0        # net withdrawals in a day, % of TVL
TVL_DROP_PCT = -10.0     # day-over-day TVL change
TVL_JUMP_PCT = 15.0
OI_MOVE_PCT = 25.0       # day-over-day open interest change
LIT_MOVE_PCT = 15.0      # LIT 24h price change
BUYBACK_GAP_HOURS = 24   # no treasury buy for this long
TREASURY_DROP_PCT = 1.0  # treasury LIT balance falls (usually the quarterly burn)


# ---------- fetching ----------

async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None) -> Any:
    for attempt in range(3):
        try:
            r = await client.get(url, params=params, headers=HEADERS)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            await asyncio.sleep(2 * (attempt + 1))


async def _metric(client: httpx.AsyncClient, kind: str) -> list[dict]:
    data = await _get(client, f"{API}/exchangeMetrics", {"period": "all", "kind": kind})
    return [{"t": int(m["timestamp"]) * 1000, "v": float(m["data"])} for m in data.get("metrics", [])]


def aggregate_buys(trades: list[dict]) -> dict[int, dict]:
    """Treasury LIT buys per UTC day: {day_ms: {lit, usd, trades}}."""
    days: dict[int, dict] = {}
    for t in trades:
        if t.get("bid_account_id") != TREASURY:
            continue
        day = int(t["timestamp"]) // DAY_MS * DAY_MS
        d = days.setdefault(day, {"lit": 0.0, "usd": 0.0, "trades": 0})
        d["lit"] += float(t["size"])
        d["usd"] += float(t["usd_amount"])
        d["trades"] += 1
    return days


async def buyback_trades(client: httpx.AsyncClient, since_ms: int, max_pages: int = 400) -> list[dict]:
    """Treasury trades on LIT/USDC, newest first, back to `since_ms`."""
    trades: list[dict] = []
    cursor = None
    for _ in range(max_pages):
        params = {"market_id": LIT_MARKET, "account_index": TREASURY,
                  "sort_by": "timestamp", "limit": 100}
        if cursor:
            params["cursor"] = cursor
        page = await _get(client, f"{API}/trades", params)
        batch = page.get("trades") or []
        trades += [t for t in batch if t["timestamp"] >= since_ms]
        cursor = page.get("next_cursor")
        if not batch or batch[-1]["timestamp"] < since_ms or not cursor:
            break
    return trades


async def treasury_lit(client: httpx.AsyncClient) -> float:
    data = await _get(client, f"{API}/account", {"by": "index", "value": TREASURY})
    for asset in data["accounts"][0].get("assets", []):
        if asset.get("symbol") == "LIT":
            return float(asset["balance"])
    return 0.0


async def lit_stats(client: httpx.AsyncClient) -> dict:
    data = await _get(client, f"{API}/exchangeStats")
    stats = {s["symbol"]: s for s in data.get("order_book_stats", [])}
    spot = stats.get("LIT/USDC") or stats.get("LIT") or {}
    return {
        "price": float(spot.get("last_trade_price") or 0),
        "change_24h": float(spot.get("daily_price_change") or 0),
        "exchange_volume_24h": float(data.get("daily_usd_volume") or 0),
    }


async def llama_protocol(client: httpx.AsyncClient) -> dict:
    data = await _get(client, f"{LLAMA}/protocol/lighter")
    tvl = [{"t": int(p["date"]) * 1000, "v": float(p["totalLiquidityUSD"])} for p in data.get("tvl", [])]
    return {"tvl": tvl[-120:], "mcap": float(data.get("mcap") or 0)}


async def llama_fees(client: httpx.AsyncClient, data_type: str) -> list[dict]:
    data = await _get(client, f"{LLAMA}/summary/fees/lighter", {"dataType": data_type})
    return [{"t": int(t) * 1000, "v": float(v)} for t, v in data.get("totalDataChart", [])][-120:]


async def snapshot(now: dt.datetime | None = None, buyback_days: int = 15) -> dict[str, Any]:
    """Every source at once; a failed source is stored as the exception."""
    now = now or dt.datetime.now(dt.timezone.utc)
    since = int(now.timestamp() * 1000) - buyback_days * DAY_MS
    async with httpx.AsyncClient(timeout=30) as client:
        async def buys():
            trades = await buyback_trades(client, since)
            return {"days": aggregate_buys(trades),
                    "last_buy_ms": max((t["timestamp"] for t in trades
                                        if t.get("bid_account_id") == TREASURY), default=None)}

        jobs = {
            "volume": _metric(client, "volume"),
            "open_interest": _metric(client, "open_interest"),
            "inflow": _metric(client, "inflow"),
            "outflow": _metric(client, "outflow"),
            "buybacks": buys(),
            "treasury_lit": treasury_lit(client),
            "lit": lit_stats(client),
            "llama": llama_protocol(client),
            "fees": llama_fees(client, "dailyFees"),
            "revenue": llama_fees(client, "dailyRevenue"),
        }
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    data = dict(zip(jobs, results))
    for name, value in data.items():
        if isinstance(value, Exception):
            log.warning("Lighter source %s failed: %s", name, value)
    return data


# ---------- helpers ----------

def _ok(data: dict, *keys: str) -> bool:
    return all(k in data and not isinstance(data[k], Exception) for k in keys)


def window_sum(series: list[dict], week: Week) -> float:
    return sum(p["v"] for p in series if week.has_ms(p["t"]))


def window_days(series: list[dict], week: Week) -> list[dict]:
    return [p for p in series if week.has_ms(p["t"])]


def last_at_or_before(series: list[dict], ms: int) -> float | None:
    best = [p for p in series if p["t"] <= ms]
    return best[-1]["v"] if best else None


def buys_in(buybacks: dict, week: Week) -> tuple[float, float, int, int]:
    """(LIT bought, USD spent, trades, days with buys) in a week."""
    days = [d for t, d in buybacks["days"].items() if week.has_ms(int(t))]
    return (sum(d["lit"] for d in days), sum(d["usd"] for d in days),
            sum(d["trades"] for d in days), sum(1 for d in days if d["lit"] > 0))


def circulating(data: dict) -> float:
    if _ok(data, "llama", "lit") and data["lit"]["price"]:
        return data["llama"]["mcap"] / data["lit"]["price"]
    return 0.0


def vs_usd(now: float, before: float) -> str:
    return versus(now, before).replace(f"({num(before)})", f"({usd(before)})")


def _day(ms: int) -> str:
    return short_date(dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date())


# ---------- weekly sections ----------

def section_buybacks(data: dict, week: Week) -> list[str]:
    lines = ["💸 LIT buybacks (treasury, LIT/USDC spot)"]
    bb = data["buybacks"]
    lit, spent, trades, active = buys_in(bb, week)
    prev_lit, prev_spent, _, _ = buys_in(bb, week.earlier())
    if not lit:
        lines.append("• No treasury buys this week")
    else:
        lines.append(f"• Bought {num(lit)} LIT for {usd(spent)} (avg ${spent / lit:,.4f}), "
                     f"{versus(lit, prev_lit)}")
        lines.append(f"  USD spent {usd(spent)} vs {usd(prev_spent)} last week · "
                     f"{trades:,} fills on {active} of 7 days · {num(lit / 7)} LIT a day")
    circ = circulating(data)
    share = f"  = {lit / LIT_TOTAL_SUPPLY * 100:.3f}% of total supply"
    if circ:
        share += f" · {lit / circ * 100:.3f}% of circulating ({num(circ)})"
        lines.append(share)
        lines.append(f"• At this pace: about {num(lit * 52)} LIT a year, "
                     f"{lit * 52 / circ * 100:.1f}% of circulating supply")
    else:
        lines.append(share)
    if _ok(data, "revenue"):
        rev = window_sum(data["revenue"], week)
        if rev:
            lines.append(f"• Buybacks were {spent / rev * 100:.0f}% of the week's revenue ({usd(rev)})")
    if _ok(data, "treasury_lit"):
        lines.append(f"• Treasury holds {num(data['treasury_lit'])} LIT "
                     "(bought LIT is burned after each quarter)")
    return lines


def section_trading(data: dict, week: Week) -> list[str]:
    lines = ["📊 Trading"]
    vol = data["volume"]
    this, last = window_sum(vol, week), window_sum(vol, week.earlier())
    lines.append(f"• Volume {usd(this)}, {vs_usd(this, last)}")
    days = window_days(vol, week)
    if days:
        top = max(days, key=lambda p: p["v"])
        low = min(days, key=lambda p: p["v"])
        lines.append(f"  Daily average {usd(this / 7)} · busiest {_day(top['t'])} ({usd(top['v'])}) · "
                     f"quietest {_day(low['t'])} ({usd(low['v'])})")
    if _ok(data, "open_interest"):
        oi = data["open_interest"]
        end = last_at_or_before(oi, week.end_ms - 1)
        start = last_at_or_before(oi, week.start_ms - 1)
        if end:
            # The API counts both sides of every position; one side is the usual OI figure.
            move = f" ({pct((end / start - 1) * 100)} over the week)" if start else ""
            lines.append(f"• Open interest {usd(end / 2)}{move}")
            lines.append(f"  Volume / OI: {this / 7 / (end / 2):.1f}x a day")
    return lines


def section_tvl(data: dict, week: Week) -> list[str]:
    lines = ["🏦 TVL & flows"]
    if _ok(data, "llama") and data["llama"]["tvl"]:
        tvl = data["llama"]["tvl"]
        now_v = tvl[-1]["v"]
        end = last_at_or_before(tvl, week.end_ms - 1)
        start = last_at_or_before(tvl, week.start_ms - 1)
        move = f", {pct((end / start - 1) * 100)} over the week" if end and start else ""
        lines.append(f"• TVL {usd(now_v)} now{move}")
    if _ok(data, "inflow", "outflow"):
        net = window_sum(data["inflow"], week) - window_sum(data["outflow"], week)
        prev = window_sum(data["inflow"], week.earlier()) - window_sum(data["outflow"], week.earlier())
        word = "Net deposits" if net >= 0 else "Net withdrawals"
        lines.append(f"• {word} {usd(abs(net))} (deposits {usd(window_sum(data['inflow'], week))}, "
                     f"withdrawals {usd(window_sum(data['outflow'], week))}); last week "
                     f"{'+' if prev >= 0 else '-'}{usd(abs(prev))}")
    return lines


def section_fees(data: dict, week: Week) -> list[str]:
    lines = ["💰 Fees & revenue (DefiLlama)"]
    for key, label in (("fees", "Fees"), ("revenue", "Revenue")):
        if _ok(data, key):
            this, last = window_sum(data[key], week), window_sum(data[key], week.earlier())
            if this:
                lines.append(f"• {label} {usd(this)}, {vs_usd(this, last)}")
    if _ok(data, "fees", "volume"):
        fees, vol = window_sum(data["fees"], week), window_sum(data["volume"], week)
        if vol:
            lines.append(f"  Fee rate {fees / vol * 10_000:.2f} bps of volume")
    return lines


def section_lit(data: dict, week: Week) -> list[str]:
    lit = data["lit"]
    lines = ["🪙 LIT"]
    price = lit["price"]
    lines.append(f"• Price ${price:,.4f} ({pct(lit['change_24h'])} 24h)")
    if _ok(data, "buybacks"):
        l1, s1, _, _ = buys_in(data["buybacks"], week)
        l0, s0, _, _ = buys_in(data["buybacks"], week.earlier())
        if l1 and l0:
            lines.append(f"  Average buyback price ${s1 / l1:,.4f} this week vs ${s0 / l0:,.4f} last week")
    if _ok(data, "llama") and data["llama"]["mcap"]:
        lines.append(f"• Market cap {usd(data['llama']['mcap'])} · FDV {usd(price * LIT_TOTAL_SUPPLY)}")
    return lines


SECTIONS = [
    (("buybacks",), section_buybacks),
    (("volume",), section_trading),
    ((), section_tvl),
    ((), section_fees),
    (("lit",), section_lit),
]


def weekly_anomalies(data: dict, week: Week) -> list[str]:
    """Days in the week that stood out, using the same rules as the alerts."""
    out = []
    if _ok(data, "volume"):
        vol = data["volume"]
        for p in window_days(vol, week):
            base = [q["v"] for q in vol if p["t"] - 30 * DAY_MS <= q["t"] < p["t"]]
            if len(base) >= 7:
                ratio = p["v"] / statistics.median(base)
                if ratio >= VOLUME_SPIKE or ratio <= VOLUME_DROP:
                    out.append(f"• {_day(p['t'])}: volume {usd(p['v'])}, {ratio:.1f}x the 30-day median")
    if _ok(data, "inflow", "outflow", "llama") and data["llama"]["tvl"]:
        outflow = {p["t"]: p["v"] for p in data["outflow"]}
        for p in window_days(data["inflow"], week):
            net = p["v"] - outflow.get(p["t"], 0.0)
            tvl = last_at_or_before(data["llama"]["tvl"], p["t"])
            if tvl and -net / tvl * 100 >= OUTFLOW_PCT:
                out.append(f"• {_day(p['t'])}: net withdrawals {usd(-net)}, {-net / tvl * 100:.1f}% of TVL")
    if _ok(data, "buybacks"):
        for i in range(7):
            day = week.start_ms + i * DAY_MS
            if not data["buybacks"]["days"].get(day, {}).get("lit"):
                out.append(f"• {_day(day)}: no LIT buybacks")
    return out


def build(data: dict[str, Any], now: dt.datetime | None = None) -> str:
    week = Week(now or dt.datetime.now(dt.timezone.utc))
    parts = [f"🟣 Lighter weekly digest\nWeek of {week.label} (UTC)"]
    for needs, fn in SECTIONS:
        if not _ok(data, *needs):
            continue
        try:
            lines = fn(data, week)
        except Exception as exc:  # a changed API shape should only blank one section
            log.warning("Lighter digest section %s failed: %s", fn.__name__, exc)
            continue
        if len(lines) > 1:
            parts.append("\n".join(lines))
    try:
        odd = weekly_anomalies(data, week)
        parts.append("\n".join(["⚠️ Stood out this week", *(odd or ["• Nothing unusual"])]))
    except Exception as exc:
        log.warning("Lighter anomalies failed: %s", exc)
    failed = sorted(k for k, v in data.items() if isinstance(v, Exception))
    footer = "app.lighter.xyz · treasury: app.lighter.xyz/explorer/accounts/0"
    if failed:
        footer = f"Unavailable this run: {', '.join(failed)}\n" + footer
    parts.append(footer)
    return "\n\n".join(parts)


async def digest(now: dt.datetime | None = None) -> str:
    return build(await snapshot(now), now)


# ---------- alerts ----------

def check_alerts(data: dict, now: dt.datetime, state: dict) -> list[tuple[str, str]]:
    """Return (dedupe key, message) for each abnormal move. `state` keeps the
    treasury balance between checks and is updated in place."""
    alerts: list[tuple[str, str]] = []
    today = now.astimezone(dt.timezone.utc).date().isoformat()
    now_ms = int(now.timestamp() * 1000)

    if _ok(data, "volume") and len(data["volume"]) > 8:
        vol = data["volume"]
        last = vol[-1]
        base = [p["v"] for p in vol[-31:-1]]
        ratio = last["v"] / statistics.median(base) if base and statistics.median(base) else 0
        if ratio >= VOLUME_SPIKE:
            alerts.append((f"lighter:vol_spike:{last['t']}",
                           f"🟣📈 Lighter volume spike: {usd(last['v'])} on {_day(last['t'])}, "
                           f"{ratio:.1f}x the 30-day median"))
        elif 0 < ratio <= VOLUME_DROP:
            alerts.append((f"lighter:vol_drop:{last['t']}",
                           f"🟣📉 Lighter volume slump: {usd(last['v'])} on {_day(last['t'])}, "
                           f"{ratio:.1f}x the 30-day median"))

    if _ok(data, "open_interest") and len(data["open_interest"]) > 1:
        a, b = data["open_interest"][-2]["v"], data["open_interest"][-1]["v"]
        if a and abs(b / a - 1) * 100 >= OI_MOVE_PCT:
            alerts.append((f"lighter:oi:{data['open_interest'][-1]['t']}",
                           f"🟣⚖️ Lighter open interest {pct((b / a - 1) * 100)} in a day, "
                           f"now {usd(b / 2)}"))

    if _ok(data, "llama") and len(data["llama"]["tvl"]) > 1:
        tvl = data["llama"]["tvl"]
        cur = tvl[-1]["v"]
        prev = last_at_or_before(tvl, tvl[-1]["t"] - DAY_MS)
        if prev:
            change = (cur / prev - 1) * 100
            if change <= TVL_DROP_PCT or change >= TVL_JUMP_PCT:
                alerts.append((f"lighter:tvl:{today}",
                               f"🟣🏦 Lighter TVL {pct(change)} in 24h, now {usd(cur)}"))

    if _ok(data, "inflow", "outflow", "llama") and data["llama"]["tvl"] and data["outflow"]:
        last_out = data["outflow"][-1]
        inflow = {p["t"]: p["v"] for p in data["inflow"]}
        net = inflow.get(last_out["t"], 0.0) - last_out["v"]
        tvl = data["llama"]["tvl"][-1]["v"]
        if tvl and -net / tvl * 100 >= OUTFLOW_PCT:
            alerts.append((f"lighter:outflow:{last_out['t']}",
                           f"🟣🚪 Lighter net withdrawals {usd(-net)} on {_day(last_out['t'])}, "
                           f"{-net / tvl * 100:.1f}% of TVL"))

    if _ok(data, "lit") and abs(data["lit"]["change_24h"]) >= LIT_MOVE_PCT:
        alerts.append((f"lighter:lit_price:{today}",
                       f"🟣🪙 LIT {pct(data['lit']['change_24h'])} in 24h, now ${data['lit']['price']:,.4f}"))

    if _ok(data, "buybacks"):
        last_buy = data["buybacks"]["last_buy_ms"]
        if last_buy is None or now_ms - last_buy >= BUYBACK_GAP_HOURS * 3_600_000:
            since = f"since {_day(last_buy)}" if last_buy else "in the last two weeks"
            alerts.append((f"lighter:buyback_gap:{today}",
                           f"🟣⏸ Lighter has made no LIT buybacks {since}"))

    if _ok(data, "treasury_lit"):
        bal = data["treasury_lit"]
        before = state.get("treasury_lit")
        if before and (before - bal) / before * 100 >= TREASURY_DROP_PCT:
            alerts.append((f"lighter:treasury:{today}",
                           f"🟣🔥 Lighter treasury LIT fell {num(before - bal)} "
                           f"({num(before)} → {num(bal)}). This is usually the quarterly burn"))
        state["treasury_lit"] = bal
    return alerts
