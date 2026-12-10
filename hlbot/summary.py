"""Daily and weekly account summaries."""

from __future__ import annotations

import asyncio
import logging

from . import fmt
from .db import Database
from .hl import HyperliquidClient

log = logging.getLogger(__name__)


def history_change(data: dict | None, key: str) -> tuple[float, float] | None:
    """(last value, last - first) of a portfolio history series, or None."""
    series = (data or {}).get(key) or []
    if not series:
        return None
    first, last = fmt.f(series[0][1]), fmt.f(series[-1][1])
    return last, last - first


def total_value(portfolio: dict | None, state: dict, spot: dict | None) -> float:
    """Total account value: Hyperliquid's own figure, else perps + spot USDC."""
    current = history_change((portfolio or {}).get("day"), "accountValueHistory")
    if current is not None:
        return current[0]
    perp = fmt.f(state.get("marginSummary", {}).get("accountValue"))
    usdc = sum(
        fmt.f(b.get("total")) for b in (spot or {}).get("balances", []) if b.get("coin") == "USDC"
    )
    return perp + usdc


def summarize_wallet(
    label: str,
    state: dict,
    fills: list[dict],
    funding: list[dict],
    portfolio: dict | None,
    period: str = "24h",
    spot: dict | None = None,
) -> str:
    window = (portfolio or {}).get("week" if period == "7d" else "day")
    positions = fmt.positions(state)
    upnl = sum(fmt.f(p.get("unrealizedPnl")) for p in positions)
    realized = sum(fmt.f(x.get("closedPnl")) for x in fills)
    fees = sum(fmt.f(x.get("fee")) for x in fills)
    fund = sum(fmt.f((x.get("delta") or {}).get("usdc")) for x in funding)
    volume = sum(fmt.f(x.get("sz")) * fmt.f(x.get("px")) for x in fills)

    acct = total_value(portfolio, state, spot)
    lines = [f"{fmt.head(label)}"]
    value_line = f"  Account value {fmt.usd(acct)}"
    value_change = history_change(window, "accountValueHistory")
    if value_change is not None:
        start = value_change[0] - value_change[1]
        rel = f" ({value_change[1] / start * 100:+.2f}%)" if start else ""
        value_line += f" · {fmt.usd(value_change[1], True)}{rel} in {period}"
    lines.append(value_line)
    pnl = history_change(window, "pnlHistory")
    if pnl is not None:
        lines.append(f"  {fmt.emoji_pnl(pnl[1])} PnL {period} {fmt.usd(pnl[1], True)} (excludes deposits/withdrawals)")
    lines.append(f"  Unrealized PnL {fmt.usd(upnl, True)}")
    lines.append(
        f"  Realized {fmt.usd(realized, True)}, fees {fmt.usd(-fees, True)}, "
        f"funding {fmt.usd(fund, True)} · {len(fills)} fills, volume {fmt.usd(volume)}"
    )
    by_coin: dict[str, float] = {}
    for x in funding:
        delta = x.get("delta") or {}
        coin = delta.get("coin", "?")
        by_coin[coin] = by_coin.get(coin, 0.0) + fmt.f(delta.get("usdc"))
    if by_coin:
        ranked = sorted(by_coin.items(), key=lambda kv: kv[1])
        lines.append(
            f"  Funding {period}: "
            + ", ".join(f"{coin} {fmt.usd(v, True)}" for coin, v in ranked)
            + f" ({len(funding)} payments)"
        )
    if positions:
        parts = []
        for p in positions:
            szi = fmt.f(p.get("szi"))
            parts.append(
                f"{p.get('coin')} {'L' if szi > 0 else 'S'} {fmt.usd(p.get('unrealizedPnl'), True)}"
            )
        lines.append("  Open: " + ", ".join(parts))
    else:
        lines.append("  No open positions")
    return "\n".join(lines)


async def build_summary(
    db: Database, hl: HyperliquidClient, update_baseline: bool = False, weekly: bool = False
) -> str:
    hours, period = (168, "7d") if weekly else (24, "24h")
    parts = ["🗓 <b>Weekly summary</b>" if weekly else "📊 <b>Daily summary</b>"]
    for address, label in db.wallets():
        try:
            state, fills, funding, spot = await asyncio.gather(
                hl.user_state(address),
                hl.fills_since(address, hours),
                hl.funding_since(address, hours),
                hl.spot_user_state(address),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("Summary failed for %s: %s", address, exc)
            parts.append(f"{fmt.head(label)} could not load data: {exc}")
            continue
        try:
            portfolio = await hl.portfolio(address)
        except Exception as exc:  # noqa: BLE001
            log.warning("Portfolio failed for %s: %s", address, exc)
            portfolio = None
        parts.append(summarize_wallet(label, state, fills, funding, portfolio, period, spot))
    if len(parts) == 1:
        parts.append("No wallets configured. Add one with /addwallet.")
    return "\n\n".join(parts)
