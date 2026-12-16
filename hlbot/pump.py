"""Pump (pump.fun, PUMP token): weekly digest focused on buybacks, and alerts.

Data, all public and keyless:
- pump.fun/pump-token: Pump's own daily buyback table (USD, SOL, PUMP bought,
  share of revenue, revenue), circulating supply and market cap. This is the
  primary buyback source.
- DefiLlama: pump.fun / PumpSwap fees, revenue, the revenue that buys back
  PUMP ("holders revenue", used if pump.fun can't be read), trading volume,
  TVL and PUMP market cap.
- Hyperliquid: PUMP price (daily candles), used to turn USD buybacks into an
  estimate of PUMP bought.
- Solana RPC: PUMP's on-chain supply. Bought-back PUMP is burned, so the
  supply falling is the burn. The bot stores the supply at each check, so the
  weekly on-chain burn appears once it has a week of history.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
import statistics
from typing import Any

import httpx

from .kinetiq import Week, num, pct, short_date, usd, versus

log = logging.getLogger(__name__)

LLAMA = "https://api.llama.fi"
HL_INFO = "https://api.hyperliquid.xyz/info"
SOLANA_RPC = "https://api.mainnet-beta.solana.com"
PUMP_MINT = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"
PUMP_PAGE = "https://pump.fun/pump-token"
TARGET_SHARE = 50.0      # % of revenue the program spends on buybacks
ORIGINAL_SUPPLY = 1_000_000_000_000  # 1T PUMP at launch
DAY_MS = 86_400_000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; pump-digest-bot/1.0)"}

# Alert thresholds
BUYBACK_SPIKE = 2.0      # day's buybacks vs 30-day median
BUYBACK_DROP = 0.4
REVENUE_SPIKE = 2.0
REVENUE_DROP = 0.5
PRICE_MOVE_PCT = 15.0    # PUMP daily candle move
TVL_DROP_PCT = -15.0
SHARE_LOW_PCT = 45.0     # a full day's buyback share below this is flagged
SUPPLY_HISTORY_DAYS = 60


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


async def _post(client: httpx.AsyncClient, url: str, body: dict) -> Any:
    for attempt in range(3):
        try:
            r = await client.post(url, json=body, headers=HEADERS)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            await asyncio.sleep(2 * (attempt + 1))


def _chart(data: dict) -> list[dict]:
    return [{"t": int(t) * 1000, "v": float(v)} for t, v in data.get("totalDataChart", [])][-120:]


async def llama_series(client: httpx.AsyncClient, kind: str, slug: str, data_type: str) -> list[dict]:
    return _chart(await _get(client, f"{LLAMA}/summary/{kind}/{slug}", {"dataType": data_type}))


async def llama_protocol(client: httpx.AsyncClient) -> dict:
    data = await _get(client, f"{LLAMA}/protocol/pump")
    tvl = [{"t": int(p["date"]) * 1000, "v": float(p["totalLiquidityUSD"])} for p in data.get("tvl", [])]
    return {"tvl": tvl[-120:], "mcap": float(data.get("mcap") or 0)}


async def price_candles(client: httpx.AsyncClient, now: dt.datetime) -> list[dict]:
    start = int(now.timestamp() * 1000) - 60 * DAY_MS
    rows = await _post(client, HL_INFO, {"type": "candleSnapshot",
                                         "req": {"coin": "PUMP", "interval": "1d", "startTime": start}})
    return [{"t": int(c["t"]), "o": float(c["o"]), "c": float(c["c"])} for c in rows]


def parse_pump_page(page: str) -> dict:
    """Pump's daily buyback rows and supply figures, from the data embedded in
    pump.fun/pump-token."""
    text = page.replace('\\"', '"')
    days = {}
    for raw in re.findall(r'\{"date":"\d{4}-\d\d-\d\d"[^{}]*"buybacksUsd"[^{}]*\}', text):
        row = json.loads(raw)
        days[row["date"]] = row
    if not days:
        raise ValueError("no buyback rows found on pump.fun/pump-token")
    out: dict[str, Any] = {"days": [days[k] for k in sorted(days)]}
    m = re.search(r'"circulatingSupply":([\d.]+),"currentMarketCap":([\d.]+)', text)
    if m:
        out["circulating"], out["mcap"] = float(m.group(1)), float(m.group(2))
    return out


async def official(client: httpx.AsyncClient) -> dict:
    r = await client.get(PUMP_PAGE, headers=HEADERS, follow_redirects=True)
    r.raise_for_status()
    return parse_pump_page(r.text)


async def onchain_supply(client: httpx.AsyncClient) -> float:
    res = await _post(client, SOLANA_RPC, {"jsonrpc": "2.0", "id": 1, "method": "getTokenSupply",
                                           "params": [PUMP_MINT]})
    return float(res["result"]["value"]["uiAmountString"])


async def snapshot(now: dt.datetime | None = None) -> dict[str, Any]:
    """Every source at once; a failed source is stored as the exception."""
    now = now or dt.datetime.now(dt.timezone.utc)
    async with httpx.AsyncClient(timeout=30) as client:
        jobs = {
            "official": official(client),
            "buybacks": llama_series(client, "fees", "pump", "dailyHoldersRevenue"),
            "revenue": llama_series(client, "fees", "pump", "dailyRevenue"),
            "fees": llama_series(client, "fees", "pump", "dailyFees"),
            "launchpad_revenue": llama_series(client, "fees", "pump.fun", "dailyRevenue"),
            "pumpswap_revenue": llama_series(client, "fees", "pumpswap", "dailyRevenue"),
            "launchpad_volume": llama_series(client, "dexs", "pump.fun", "dailyVolume"),
            "pumpswap_volume": llama_series(client, "dexs", "pumpswap", "dailyVolume"),
            "llama": llama_protocol(client),
            "price": price_candles(client, now),
            "supply": onchain_supply(client),
        }
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    data = dict(zip(jobs, results))
    for name, value in data.items():
        if isinstance(value, Exception):
            log.warning("Pump source %s failed: %s", name, value)
    return data


# ---------- helpers ----------

def _ok(data: dict, *keys: str) -> bool:
    return all(k in data and not isinstance(data[k], Exception) for k in keys)


def _day_ms(date: str) -> int:
    d = dt.date.fromisoformat(date)
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp() * 1000)


def prepare(data: dict) -> dict:
    """Use pump.fun's own buyback table where it loaded: its full days become
    the buyback series (DefiLlama's stays under `llama_buybacks`), with exact
    PUMP bought, SOL spent, revenue and transaction counts per day."""
    if not _ok(data, "official") or "days" not in data["official"]:
        return data
    rows = [r for r in data["official"]["days"] if not r.get("isPartial")]
    if not rows:
        return data
    out = dict(data)
    if "buybacks" in data:
        out["llama_buybacks"] = data["buybacks"]

    def series(field: str) -> list[dict]:
        return [{"t": _day_ms(r["date"]), "v": float(r.get(field) or 0)} for r in rows]

    out["buybacks"] = series("buybacksUsd")
    out["bought"] = series("pumpTokensBought")
    out["sol"] = series("buybacksSol")
    out["official_revenue"] = series("revenueUsd")
    out["txs"] = series("transactionCount")
    out["share"] = series("buybackPercentage")
    out["cumulative"] = float(rows[-1].get("cumulativeBuybackUsd") or 0)
    return out


def window_sum(series: list[dict], week: Week) -> float:
    return sum(p["v"] for p in series if week.has_ms(p["t"]))


def last_at_or_before(series: list[dict], ms: int) -> float | None:
    best = [p for p in series if p["t"] <= ms]
    return best[-1]["v"] if best else None


def _day(ms: int) -> str:
    return short_date(dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date())


def vs_usd(now: float, before: float) -> str:
    return versus(now, before).replace(f"({num(before)})", f"({usd(before)})")


def series_week(series: list[dict], week: Week) -> tuple[Week, str]:
    """`week`, or the 7 days ending at the series' last day if DefiLlama
    hasn't filled the final day yet (with a note saying so)."""
    if series and series[-1]["t"] < week.end_ms - DAY_MS:
        last = series[-1]["t"]
        return Week(dt.datetime.fromtimestamp(last / 1000 + 86400, dt.timezone.utc)), f" (7 days to {_day(last)})"
    return week, ""


def data_week(data: dict, now: dt.datetime) -> Week:
    """7 full days ending at the last full day there is buyback data for, so a
    lagging day isn't counted as zero."""
    week = Week(now)
    if _ok(data, "buybacks") and data["buybacks"]:
        last = data["buybacks"][-1]["t"]
        end = dt.datetime.fromtimestamp(last / 1000 + 86400, dt.timezone.utc)
        if end < week.end:
            week = Week(end)
    return week


def close_on(candles: list[dict], ms: int) -> float | None:
    day = [c for c in candles if c["t"] <= ms]
    return day[-1]["c"] if day else None


def pump_bought(data: dict, week: Week) -> float | None:
    """PUMP bought: exact from pump.fun's table, otherwise estimated as each
    day's USD buybacks ÷ that day's PUMP close."""
    if "bought" in data:
        return window_sum(data["bought"], week)
    if not _ok(data, "price") or not data["price"]:
        return None
    total = 0.0
    for p in data["buybacks"]:
        if week.has_ms(p["t"]) and p["v"]:
            price = close_on(data["price"], p["t"])
            if not price:
                return None
            total += p["v"] / price
    return total


def price_now(data: dict) -> float | None:
    return data["price"][-1]["c"] if _ok(data, "price") and data["price"] else None


def circulating(data: dict) -> float:
    if _ok(data, "official") and data["official"].get("circulating"):
        return data["official"]["circulating"]
    price = price_now(data)
    if _ok(data, "llama") and price:
        return data["llama"]["mcap"] / price
    return 0.0


def market_cap(data: dict) -> float:
    if _ok(data, "official") and data["official"].get("mcap"):
        return data["official"]["mcap"]
    if _ok(data, "llama"):
        return data["llama"].get("mcap") or 0.0
    return 0.0


def supply_on(history: dict[str, float], day: dt.date) -> float | None:
    """Stored on-chain supply for a UTC day, or the closest day within one day."""
    for delta in (0, -1, 1):
        key = (day + dt.timedelta(days=delta)).isoformat()
        if key in history:
            return history[key]
    return None


def record_supply(state: dict, now: dt.datetime, supply: float) -> None:
    hist = state.setdefault("supply", {})
    hist[now.astimezone(dt.timezone.utc).date().isoformat()] = supply
    for key in sorted(hist)[:-SUPPLY_HISTORY_DAYS]:
        del hist[key]


# ---------- weekly sections ----------

def section_buybacks(data: dict, week: Week, state: dict) -> list[str]:
    lines = ["💸 PUMP buybacks & burns"]
    bb = data["buybacks"]
    this, last = window_sum(bb, week), window_sum(bb, week.earlier())
    month = [window_sum(bb, week.earlier(n)) for n in range(4)]
    lines.append(f"• Buybacks {usd(this)}, {vs_usd(this, last)}")
    days = [p for p in bb if week.has_ms(p["t"])]
    if days:
        top = max(days, key=lambda p: p["v"])
        active = sum(1 for p in days if p["v"] > 0)
        lines.append(f"  {usd(this / 7)} a day · biggest {_day(top['t'])} ({usd(top['v'])}) · "
                     f"buybacks on {active} of 7 days")
    lines.append(f"• Last 4 weeks: {usd(sum(month))} "
                 f"(oldest to newest: {' → '.join(usd(m) for m in reversed(month))})")

    exact = "bought" in data
    bought = pump_bought(data, week)
    bought_before = pump_bought(data, week.earlier())
    circ = circulating(data)
    if bought:
        line = f"• {num(bought)} PUMP bought" if exact else f"• ≈ {num(bought)} PUMP bought (at each day's price)"
        if bought_before:
            line += f", {versus(bought, bought_before)}"
        lines.append(line)
        if exact:
            sol, txs = window_sum(data["sol"], week), window_sum(data["txs"], week)
            lines.append(f"  Paid {num(sol)} SOL in {int(txs):,} buyback transactions")
        share = f"  = {bought / ORIGINAL_SUPPLY * 100:.3f}% of the original 1T supply"
        if circ:
            share += f" · {bought / circ * 100:.3f}% of circulating ({num(circ)})"
        lines.append(share)
        lines.append(f"  Average buyback price ${this / bought:,.6f}")
        if circ:
            lines.append(f"• At this pace: about {num(bought * 52)} PUMP a year, "
                         f"{bought * 52 / circ * 100:.1f}% of circulating supply")

    if "official_revenue" in data:
        rev = window_sum(data["official_revenue"], week)
        if rev:
            share = this / rev * 100
            low = [p for p in data["share"] if week.has_ms(p["t"]) and p["v"] < SHARE_LOW_PCT]
            lines.append(f"• Buybacks were {share:.1f}% of revenue ({usd(rev)}); "
                         f"the target is {TARGET_SHARE:.0f}%")
            if low:
                lines.append("  Below " + f"{SHARE_LOW_PCT:.0f}% on " +
                             ", ".join(f"{_day(p['t'])} ({p['v']:.1f}%)" for p in low))
    elif _ok(data, "revenue"):
        rev = window_sum(data["revenue"], week)
        if rev:
            lines.append(f"• Buybacks were {this / rev * 100:.0f}% of total revenue ({usd(rev)})")
    if data.get("cumulative"):
        lines.append(f"• All-time buybacks: {usd(data['cumulative'])} since July 2025")

    if _ok(data, "supply"):
        supply = data["supply"]
        burned = ORIGINAL_SUPPLY - supply
        lines.append(f"• On-chain supply {num(supply)}: {num(burned)} PUMP burned since launch "
                     f"({burned / ORIGINAL_SUPPLY * 100:.1f}% of 1T)")
        hist = state.get("supply", {})
        start = supply_on(hist, week.start.date())
        end = supply_on(hist, week.end.date()) or supply
        if start:
            lines.append(f"  Burned this week on-chain: {num(start - end)} PUMP")
        else:
            lines.append("  Weekly on-chain burn shows once the bot has a week of supply history")
    return lines


def section_revenue(data: dict, week: Week, state: dict) -> list[str]:
    lines = ["💰 Revenue & fees"]
    if "official_revenue" in data:
        rev = data["official_revenue"]
        this, last = window_sum(rev, week), window_sum(rev, week.earlier())
        lines.append(f"• Revenue {usd(this)}, {vs_usd(this, last)} (pump.fun)")
    for key, label in (("fees", "Fees"), ("revenue", "Revenue")):
        if key == "revenue" and "official_revenue" in data:
            continue
        if _ok(data, key) and data[key]:
            wk, note = series_week(data[key], week)
            this, last = window_sum(data[key], wk), window_sum(data[key], wk.earlier())
            lines.append(f"• {label} {usd(this)}, {vs_usd(this, last)} (DefiLlama){note}")
    parts = []
    for key, label in (("launchpad_revenue", "pump.fun launchpad"), ("pumpswap_revenue", "PumpSwap")):
        if _ok(data, key):
            wk, note = series_week(data[key], week)
            parts.append(f"{label} {usd(window_sum(data[key], wk))}{note}")
    if parts:
        lines.append("  Revenue by product: " + " · ".join(parts))
    return lines


def section_volume(data: dict, week: Week, state: dict) -> list[str]:
    lines = ["📊 Trading volume"]
    for key, label in (("launchpad_volume", "pump.fun launchpad"), ("pumpswap_volume", "PumpSwap")):
        if _ok(data, key) and data[key]:
            wk, note = series_week(data[key], week)
            this, last = window_sum(data[key], wk), window_sum(data[key], wk.earlier())
            lines.append(f"• {label} {usd(this)}, {vs_usd(this, last)}{note}")
    if _ok(data, "llama") and data["llama"]["tvl"]:
        tvl = data["llama"]["tvl"]
        end, start = last_at_or_before(tvl, week.end_ms - 1), last_at_or_before(tvl, week.start_ms - 1)
        move = f" ({pct((end / start - 1) * 100)} over the week)" if end and start else ""
        lines.append(f"• TVL {usd(tvl[-1]['v'])}{move}")
    return lines


def section_token(data: dict, week: Week, state: dict) -> list[str]:
    lines = ["🪙 PUMP"]
    price = price_now(data)
    candles = data["price"]
    start = close_on(candles, week.start_ms - 1)
    end = close_on(candles, week.end_ms - 1)
    move = f" ({pct((end / start - 1) * 100)} over the week)" if start and end else ""
    lines.append(f"• Price ${price:,.6f}{move}")
    mcap = market_cap(data)
    if mcap:
        lines.append(f"• Market cap {usd(mcap)} · circulating {num(circulating(data))} PUMP")
        if _ok(data, "buybacks"):
            yearly = window_sum(data["buybacks"], week) * 52
            lines.append(f"  Buybacks at this week's pace = {yearly / mcap * 100:.1f}% of market cap a year")
    return lines


SECTIONS = [
    (("buybacks",), section_buybacks),
    ((), section_revenue),
    ((), section_volume),
    (("price",), section_token),
]


def weekly_anomalies(data: dict, week: Week) -> list[str]:
    out = []
    for key, label, hi, lo in (("buybacks", "buybacks", BUYBACK_SPIKE, BUYBACK_DROP),
                               ("revenue", "revenue", REVENUE_SPIKE, REVENUE_DROP)):
        if not _ok(data, key):
            continue
        series = data[key]
        for p in series:
            if not week.has_ms(p["t"]):
                continue
            base = [q["v"] for q in series if p["t"] - 30 * DAY_MS <= q["t"] < p["t"]]
            if len(base) < 7 or not statistics.median(base):
                continue
            ratio = p["v"] / statistics.median(base)
            if p["v"] == 0 and key == "buybacks":
                out.append(f"• {_day(p['t'])}: no buybacks")
            elif ratio >= hi or ratio <= lo:
                out.append(f"• {_day(p['t'])}: {label} {usd(p['v'])}, {ratio:.1f}x the 30-day median")
    return out


def build(data: dict[str, Any], now: dt.datetime | None = None, state: dict | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    state = state or {}
    data = prepare(data)
    week = data_week(data, now)
    parts = [f"🟢 Pump weekly digest\nWeek of {week.label} (UTC)"]
    for needs, fn in SECTIONS:
        if not _ok(data, *needs):
            continue
        try:
            lines = fn(data, week, state)
        except Exception as exc:  # a changed API shape should only blank one section
            log.warning("Pump digest section %s failed: %s", fn.__name__, exc)
            continue
        if len(lines) > 1:
            parts.append("\n".join(lines))
    try:
        odd = weekly_anomalies(data, week)
        parts.append("\n".join(["⚠️ Stood out this week", *(odd or ["• Nothing unusual"])]))
    except Exception as exc:
        log.warning("Pump anomalies failed: %s", exc)
    failed = sorted(k for k, v in data.items() if isinstance(v, Exception))
    footer = "pump.fun/pump-token · defillama.com/protocol/pump"
    if failed:
        footer = f"Unavailable this run: {', '.join(failed)}\n" + footer
    parts.append(footer)
    return "\n\n".join(parts)


async def digest(state: dict | None = None, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    data = await snapshot(now)
    if state is not None and _ok(data, "supply"):
        record_supply(state, now, data["supply"])
    return build(data, now, state)


# ---------- alerts ----------

def check_alerts(data: dict, now: dt.datetime, state: dict) -> list[tuple[str, str]]:
    """(dedupe key, message) for each abnormal move. Records the on-chain
    supply in `state` as a side effect."""
    alerts: list[tuple[str, str]] = []
    today = now.astimezone(dt.timezone.utc).date().isoformat()
    data = prepare(data)
    src = "pump.fun" if "bought" in data else "DefiLlama"

    for key, label, hi, lo in (("buybacks", "buybacks", BUYBACK_SPIKE, BUYBACK_DROP),
                               ("revenue", "revenue", REVENUE_SPIKE, REVENUE_DROP)):
        if not _ok(data, key) or len(data[key]) < 8:
            continue
        series = data[key]
        last = series[-1]
        base = [p["v"] for p in series[-31:-1]]
        median = statistics.median(base) if base else 0
        if not median:
            continue
        ratio = last["v"] / median
        if key == "buybacks" and last["v"] == 0:
            alerts.append((f"pump:buyback_zero:{last['t']}",
                           f"🟢⏸ Pump made no PUMP buybacks on {_day(last['t'])} ({src})"))
        elif ratio >= hi:
            alerts.append((f"pump:{key}_spike:{last['t']}",
                           f"🟢📈 Pump {label} {usd(last['v'])} on {_day(last['t'])}, "
                           f"{ratio:.1f}x the 30-day median"))
        elif ratio <= lo:
            alerts.append((f"pump:{key}_drop:{last['t']}",
                           f"🟢📉 Pump {label} only {usd(last['v'])} on {_day(last['t'])}, "
                           f"{ratio:.1f}x the 30-day median"))

    if "share" in data and data["share"]:
        last = data["share"][-1]
        if 0 < last["v"] < SHARE_LOW_PCT:
            alerts.append((f"pump:share_low:{last['t']}",
                           f"🟢⚠️ Pump spent only {last['v']:.1f}% of revenue on buybacks on "
                           f"{_day(last['t'])} (target {TARGET_SHARE:.0f}%)"))

    if _ok(data, "price") and data["price"]:
        c = data["price"][-1]
        prev = data["price"][-2]["c"] if len(data["price"]) > 1 else c["o"]
        move = (c["c"] / prev - 1) * 100 if prev else 0
        if abs(move) >= PRICE_MOVE_PCT:
            alerts.append((f"pump:price:{today}", f"🟢🪙 PUMP {pct(move)} since yesterday's close, "
                                                  f"now ${c['c']:,.6f}"))

    if _ok(data, "llama") and len(data["llama"]["tvl"]) > 1:
        tvl = data["llama"]["tvl"]
        prev = last_at_or_before(tvl, tvl[-1]["t"] - DAY_MS)
        if prev:
            change = (tvl[-1]["v"] / prev - 1) * 100
            if change <= TVL_DROP_PCT:
                alerts.append((f"pump:tvl:{today}", f"🟢🏦 PumpSwap TVL {pct(change)} in 24h, "
                                                    f"now {usd(tvl[-1]['v'])}"))

    if _ok(data, "supply"):
        supply = data["supply"]
        prev = state.get("last_supply")
        if prev and supply > prev * 1.0001:
            alerts.append((f"pump:mint:{today}",
                           f"🟢⚠️ PUMP on-chain supply went up by {num(supply - prev)} "
                           f"({num(prev)} → {num(supply)}). New tokens were minted"))
        state["last_supply"] = supply
        record_supply(state, now, supply)
    return alerts
