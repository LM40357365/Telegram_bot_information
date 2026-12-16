"""Venice (VVV): weekly digest focused on VVV buy-and-burns, and alerts.

Data, all public and keyless:
- Venice's own token API (the data behind venice.ai/token): supply,
  circulating supply, staked and DIEM-locked VVV, price and market cap,
  staking APR and daily emissions, total burned and monthly burn history.
- Base RPC: VVV burns are sent to the zero address, so its VVV balance is
  the running burn total. Reading it at each week boundary gives the exact
  VVV burned per week, and the token's supply at the same blocks gives the
  net supply change (emissions minus burns).
- DefiLlama: USD value of VVV bought back and burned per day.
- Hyperliquid: VVV price (daily candles).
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

VENICE_API = "https://outerface.venice.ai/api/app/vvv"
LLAMA = "https://api.llama.fi"
HL_INFO = "https://api.hyperliquid.xyz/info"
BASE_RPC = "https://mainnet.base.org"
VVV = "0xacfe6019ed1a7dc6f7b508c02d1b04ec88cc21bf"
BURN_ADDRESS = "0x0000000000000000000000000000000000000000"
WEI = 10 ** 18
DAY_MS = 86_400_000
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; venice-digest-bot/1.0)"}
WEEKS_BACK = 4  # weeks of on-chain burn history in the digest

# alert thresholds
BIG_BURN_VVV = 5_000       # VVV burned between two checks
BURN_SPIKE = 3.0           # day's USD burn vs 30-day median
PRICE_MOVE_PCT = 15.0
STAKED_DROP_PCT = -3.0     # staked VVV vs a day earlier


# ---------- fetching ----------

async def _get(client: httpx.AsyncClient, url: str, params: dict | None = None) -> Any:
    r = await client.get(url, params=params, headers=HEADERS)
    r.raise_for_status()
    return r.json()


async def _post(client: httpx.AsyncClient, url: str, body: dict) -> Any:
    r = await client.post(url, json=body, headers=HEADERS)
    r.raise_for_status()
    return r.json()


async def venice(client: httpx.AsyncClient) -> dict:
    """Venice's official token figures, converted from base units to VVV."""
    stats, yld, burn, hist, diem = await asyncio.gather(
        _get(client, f"{VENICE_API}/vvv_stats"),
        _get(client, f"{VENICE_API}/vvv_staking_yield"),
        _get(client, f"{VENICE_API}/vvv_burn_stats"),
        _get(client, f"{VENICE_API}/vvv_burn_history"),
        _get(client, f"{VENICE_API}/diem_stats"),
    )

    def vvv(x: str) -> float:
        return float(x) / WEI

    return {
        "supply": vvv(stats["totalSupplyCryptoBaseUnit"]),
        "circulating": vvv(stats["circulatingSupplyCryptoBaseUnit"]),
        "staked": vvv(stats["totalStakedCryptoBaseUnit"]),
        "locked": vvv(stats["totalLockedCryptoBaseUnit"]),
        "price": float(stats["price"]),
        "mcap": float(stats["marketCap"]),
        "price_24h": float(stats["priceDelta24H"]),
        "apr": float(yld["stakingAprRatio"]) * 100,
        "daily_emissions": vvv(yld["totalEmissionsCryptoBaseUnit"]),
        "burned": vvv(burn["totalBurnedCryptoBaseUnit"]),
        "burned_pct": float(burn["percentOfTotalSupplyBurned"]),
        "months": [{"month": m["yearMonth"], "name": m["monthName"], "vvv": vvv(m["burnedCryptoBaseUnit"]),
                    "usd": float(m["burnedFiatUsd"]) if m.get("burnedFiatUsd") else None}
                   for m in hist["burnHistory"]],
        "diem_supply": vvv(diem["totalSupplyCryptoBaseUnit"]),
        "diem_target": vvv(diem["targetSupplyCryptoBaseUnit"]),
        "diem_rate": float(diem["mintRateDiemPerStakedVvv"]),
    }


async def _rpc(client: httpx.AsyncClient, method: str, params: list) -> Any:
    res = await _post(client, BASE_RPC, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if "error" in res:
        raise RuntimeError(f"Base RPC {method}: {res['error']}")
    return res["result"]


async def _block(client: httpx.AsyncClient, tag: str | int) -> tuple[int, int]:
    b = await _rpc(client, "eth_getBlockByNumber", [tag if isinstance(tag, str) else hex(tag), False])
    return int(b["number"], 16), int(b["timestamp"], 16)


async def block_at(client: httpx.AsyncClient, ts: int, latest: tuple[int, int], rate: float) -> int:
    """Last block at or before unix time `ts` (Base blocks come at a steady
    rate, so a few corrections land on it)."""
    n = latest[0] - int((latest[1] - ts) / rate)
    for _ in range(6):
        n = min(n, latest[0])
        _, t = await _block(client, n)
        step = int((ts - t) / rate)
        if step == 0:
            break
        n += step
    while (await _block(client, n))[1] > ts:
        n -= 1
    return n


async def _uint(client: httpx.AsyncClient, data: str, block: int) -> float:
    return int(await _rpc(client, "eth_call", [{"to": VVV, "data": data}, hex(block)]), 16) / WEI


async def onchain(client: httpx.AsyncClient, now: dt.datetime) -> dict:
    """Zero-address VVV balance (= total burned) and on-chain supply at now and
    at each of the last WEEKS_BACK + 1 UTC week boundaries."""
    latest = await _block(client, "latest")
    back = await _block(client, latest[0] - 1_000_000)
    rate = (latest[1] - back[1]) / (latest[0] - back[0])
    end = Week(now).end
    times = [int((end - dt.timedelta(days=7 * i)).timestamp()) for i in range(WEEKS_BACK + 1)]
    blocks = [latest[0]] + [await block_at(client, t, latest, rate) for t in times]
    balance = "0x70a08231" + BURN_ADDRESS[2:].rjust(64, "0")
    points = []
    for ts, b in zip([latest[1]] + times, blocks):
        burned, supply = await asyncio.gather(_uint(client, balance, b), _uint(client, "0x18160ddd", b))
        points.append({"t": ts * 1000, "block": b, "burned": burned, "supply": supply - burned})
    return {"now": points[0], "weeks": points[1:]}  # weeks[0] = this week's end, newest first


async def llama_burns(client: httpx.AsyncClient) -> list[dict]:
    data = await _get(client, f"{LLAMA}/summary/fees/venice", {"dataType": "dailyHoldersRevenue"})
    return [{"t": int(t) * 1000, "v": float(v)} for t, v in data.get("totalDataChart", [])]


async def price_candles(client: httpx.AsyncClient, now: dt.datetime) -> list[dict]:
    start = int(now.timestamp() * 1000) - 60 * DAY_MS
    rows = await _post(client, HL_INFO, {"type": "candleSnapshot",
                                         "req": {"coin": "VVV", "interval": "1d", "startTime": start}})
    return [{"t": int(c["t"]), "o": float(c["o"]), "c": float(c["c"])} for c in rows]


async def snapshot(now: dt.datetime | None = None) -> dict[str, Any]:
    """Every source at once; a failed source is stored as the exception."""
    now = now or dt.datetime.now(dt.timezone.utc)
    async with httpx.AsyncClient(timeout=30) as client:
        jobs = {
            "venice": venice(client),
            "onchain": onchain(client, now),
            "burns": llama_burns(client),
            "price": price_candles(client, now),
        }
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    data = dict(zip(jobs, results))
    for name, value in data.items():
        if isinstance(value, Exception):
            log.warning("Venice source %s failed: %s", name, value)
    return data


# ---------- helpers ----------

def _ok(data: dict, *keys: str) -> bool:
    return all(k in data and not isinstance(data[k], Exception) for k in keys)


def window_sum(series: list[dict], week: Week) -> float:
    return sum(p["v"] for p in series if week.has_ms(p["t"]))


def last_at_or_before(series: list[dict], ms: int) -> float | None:
    best = [p for p in series if p["t"] <= ms]
    return best[-1]["v"] if best else None


def _day(ms: int) -> str:
    return short_date(dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date())


def vs_usd(now: float, before: float) -> str:
    return versus(now, before).replace(f"({num(before)})", f"({usd(before)})")


def weekly_burns(data: dict) -> list[float]:
    """VVV burned in each of the last WEEKS_BACK weeks, newest first (on-chain)."""
    w = data["onchain"]["weeks"]
    return [w[i]["burned"] - w[i + 1]["burned"] for i in range(len(w) - 1)]


def close_on(candles: list[dict], ms: int) -> float | None:
    day = [c for c in candles if c["t"] <= ms]
    return day[-1]["c"] if day else None


# ---------- weekly sections ----------

def section_burns(data: dict, week: Week) -> list[str]:
    lines = ["🔥 VVV buy-and-burn"]
    v = data["venice"] if _ok(data, "venice") else None
    if _ok(data, "onchain"):
        weeks = weekly_burns(data)
        this, last = weeks[0], weeks[1]
        line = f"• Burned {num(this)} VVV, {versus(this, last)}"
        if _ok(data, "burns"):
            usd_this = window_sum(data["burns"], week)
            line += f"\n  Worth {usd(usd_this)}, {vs_usd(usd_this, window_sum(data['burns'], week.earlier()))}"
        lines.append(line)
        if v:
            lines.append(f"  = {this / v['supply'] * 100:.3f}% of supply · "
                         f"{this / v['circulating'] * 100:.3f}% of circulating ({num(v['circulating'])})")
        lines.append(f"• Last {len(weeks)} weeks: {num(sum(weeks))} VVV "
                     f"(oldest to newest: {' → '.join(num(x) for x in reversed(weeks))})")
    elif _ok(data, "burns"):
        usd_this = window_sum(data["burns"], week)
        lines.append(f"• Burned {usd(usd_this)} of VVV, {vs_usd(usd_this, window_sum(data['burns'], week.earlier()))}")

    if _ok(data, "burns"):
        days = [p for p in data["burns"] if week.has_ms(p["t"])]
        if days:
            top = max(days, key=lambda p: p["v"])
            active = sum(1 for p in days if p["v"] > 0)
            lines.append(f"  {usd(sum(p['v'] for p in days) / 7)} a day · biggest {_day(top['t'])} "
                         f"({usd(top['v'])}) · burns on {active} of 7 days")

    if v:
        if _ok(data, "onchain"):
            emitted = v["daily_emissions"] * 7
            w = data["onchain"]["weeks"]
            net = w[0]["supply"] - w[1]["supply"]
            lines.append(f"• vs emissions: about {num(emitted)} VVV a week go to stakers, so burns offset "
                         f"{weekly_burns(data)[0] / emitted * 100:.0f}% of them")
            lines.append(f"  Net supply this week: {'+' if net >= 0 else '-'}{num(abs(net))} VVV "
                         f"({'inflationary' if net > 0 else 'deflationary'})")
        if v["months"]:
            cur = v["months"][-1]
            prev = v["months"][-2] if len(v["months"]) > 1 else None
            line = f"• {cur['name']} so far: {num(cur['vvv'])} VVV"
            if cur["usd"]:
                line += f" ({usd(cur['usd'])})"
            if prev:
                line += f" · all of {prev['name']}: {num(prev['vvv'])} VVV"
                if prev["usd"]:
                    line += f" ({usd(prev['usd'])})"
            lines.append(line)
        minted = v["burned"] + v["supply"]
        lines.append(f"• Total burned: {num(v['burned'])} VVV, {v['burned'] / minted * 100:.1f}% of all VVV "
                     f"ever minted ({v['burned_pct']:.1f}% of today's supply, as venice.ai shows it)")
    return lines


def section_staking(data: dict, week: Week) -> list[str]:
    lines = ["🥩 Staking & DIEM"]
    v = data["venice"]
    lines.append(f"• Staked {num(v['staked'])} VVV ({v['staked'] / v['supply'] * 100:.1f}% of supply) · "
                 f"APR {v['apr']:.2f}%")
    lines.append(f"• Locked to mint DIEM: {num(v['locked'])} VVV · DIEM supply "
                 f"{num(v['diem_supply'])} of {num(v['diem_target'])} target")
    lines.append(f"• Emissions: {num(v['daily_emissions'])} VVV a day "
                 f"({num(v['daily_emissions'] * 365)} a year)")
    return lines


def section_token(data: dict, week: Week) -> list[str]:
    lines = ["🪙 VVV"]
    v = data["venice"] if _ok(data, "venice") else None
    move = ""
    if _ok(data, "price") and data["price"]:
        start, end = close_on(data["price"], week.start_ms - 1), close_on(data["price"], week.end_ms - 1)
        if start and end:
            move = f" ({pct((end / start - 1) * 100)} over the week)"
    price = v["price"] if v else (data["price"][-1]["c"] if _ok(data, "price") and data["price"] else None)
    if price:
        lines.append(f"• Price ${price:,.2f}{move}")
    if v:
        lines.append(f"• Market cap {usd(v['mcap'])} · circulating {num(v['circulating'])} of "
                     f"{num(v['supply'])} VVV")
        if _ok(data, "onchain"):
            yearly = weekly_burns(data)[0] * 52
            lines.append(f"  Burns at this week's pace = {yearly / v['circulating'] * 100:.1f}% "
                         f"of circulating supply a year")
    return lines


SECTIONS = [
    ((), section_burns),
    (("venice",), section_staking),
    ((), section_token),
]


def weekly_anomalies(data: dict, week: Week) -> list[str]:
    out = []
    if _ok(data, "burns"):
        series = data["burns"]
        for p in series:
            if not week.has_ms(p["t"]):
                continue
            base = [q["v"] for q in series if p["t"] - 30 * DAY_MS <= q["t"] < p["t"]]
            if len(base) < 7 or not statistics.median(base):
                continue
            ratio = p["v"] / statistics.median(base)
            if p["v"] == 0:
                out.append(f"• {_day(p['t'])}: no burns")
            elif ratio >= BURN_SPIKE:
                out.append(f"• {_day(p['t'])}: {usd(p['v'])} burned, {ratio:.1f}x the 30-day median "
                           f"(likely the monthly discretionary burn)")
    if _ok(data, "price") and data["price"]:
        c = data["price"]
        for i in range(1, len(c)):
            if week.has_ms(c[i]["t"]) and c[i - 1]["c"]:
                move = (c[i]["c"] / c[i - 1]["c"] - 1) * 100
                if abs(move) >= PRICE_MOVE_PCT:
                    out.append(f"• {_day(c[i]['t'])}: VVV {pct(move)} on the day")
    return out


def build(data: dict[str, Any], now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    week = Week(now)
    parts = [f"🎭 Venice (VVV) weekly digest\nWeek of {week.label} (UTC)"]
    for needs, fn in SECTIONS:
        if not _ok(data, *needs):
            continue
        try:
            lines = fn(data, week)
        except Exception as exc:  # a changed API shape should only blank one section
            log.warning("Venice digest section %s failed: %s", fn.__name__, exc)
            continue
        if len(lines) > 1:
            parts.append("\n".join(lines))
    try:
        odd = weekly_anomalies(data, week)
        parts.append("\n".join(["⚠️ Stood out this week", *(odd or ["• Nothing unusual"])]))
    except Exception as exc:
        log.warning("Venice anomalies failed: %s", exc)
    failed = sorted(k for k, v in data.items() if isinstance(v, Exception))
    footer = "venice.ai/token · defillama.com/protocol/venice"
    if failed:
        footer = f"Unavailable this run: {', '.join(failed)}\n" + footer
    parts.append(footer)
    return "\n\n".join(parts)


async def digest(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    return build(await snapshot(now), now)


# ---------- alerts ----------

async def alert_snapshot(now: dt.datetime | None = None) -> dict[str, Any]:
    """The lighter set of sources the alerts need (no week-by-week block lookups)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    async with httpx.AsyncClient(timeout=30) as client:
        async def burned_now() -> float:
            return await _uint(client, "0x70a08231" + BURN_ADDRESS[2:].rjust(64, "0"),
                               (await _block(client, "latest"))[0])
        jobs = {"venice": venice(client), "burned_now": burned_now(),
                "burns": llama_burns(client), "price": price_candles(client, now)}
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    data = dict(zip(jobs, results))
    for name, value in data.items():
        if isinstance(value, Exception):
            log.warning("Venice alert source %s failed: %s", name, value)
    return data


def check_alerts(data: dict, now: dt.datetime, state: dict) -> list[tuple[str, str]]:
    """(dedupe key, message) for each abnormal move. Keeps the last burned
    total and staked amounts in `state`."""
    alerts: list[tuple[str, str]] = []
    today = now.astimezone(dt.timezone.utc).date().isoformat()

    if _ok(data, "burned_now"):
        burned = data["burned_now"]
        prev = state.get("burned")
        if prev is not None and burned - prev >= BIG_BURN_VVV:
            price = data["venice"]["price"] if _ok(data, "venice") else None
            worth = f" (about {usd((burned - prev) * price)})" if price else ""
            alerts.append((f"venice:big_burn:{round(burned)}",
                           f"🎭🔥 Venice just burned {num(burned - prev)} VVV{worth}. "
                           f"Total burned now {num(burned)} VVV"))
        state["burned"] = burned

    if _ok(data, "burns") and len(data["burns"]) >= 8:
        series = data["burns"]
        last = series[-2]  # the newest entry is today's partial day
        base = [p["v"] for p in series[-32:-2]]
        median = statistics.median(base) if base else 0
        if median and last["v"] == 0:
            alerts.append((f"venice:no_burn:{last['t']}",
                           f"🎭⏸ No VVV burns on {_day(last['t'])} (DefiLlama)"))

    if _ok(data, "price") and len(data["price"]) > 1:
        c, prev = data["price"][-1], data["price"][-2]["c"]
        move = (c["c"] / prev - 1) * 100 if prev else 0
        if abs(move) >= PRICE_MOVE_PCT:
            alerts.append((f"venice:price:{today}", f"🎭🪙 VVV {pct(move)} since yesterday's close, "
                                                    f"now ${c['c']:,.2f}"))

    if _ok(data, "venice"):
        staked = data["venice"]["staked"]
        hist = state.setdefault("staked", {})
        hist[now.astimezone(dt.timezone.utc).isoformat(timespec="hours")] = staked
        cutoff = (now - dt.timedelta(hours=24)).astimezone(dt.timezone.utc).isoformat(timespec="hours")
        older = [k for k in sorted(hist) if k <= cutoff]
        if older:
            base = hist[older[-1]]
            change = (staked / base - 1) * 100 if base else 0
            if change <= STAKED_DROP_PCT:
                alerts.append((f"venice:unstake:{today}",
                               f"🎭📉 Staked VVV {pct(change)} in 24h: {num(base)} → {num(staked)}"))
            for k in older[:-1]:
                del hist[k]
    return alerts
