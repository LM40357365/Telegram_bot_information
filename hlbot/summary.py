"""Daily account summary."""

from __future__ import annotations

import asyncio
import logging

from . import fmt
from .db import Database
from .hl import HyperliquidClient

log = logging.getLogger(__name__)


def summarize_wallet(
    label: str,
    state: dict,
    fills: list[dict],
    funding: list[dict],
    previous_value: float | None,
    period: str = "24h",
) -> str:
    ms = state.get("marginSummary", {})
    acct = fmt.f(ms.get("accountValue"))
    positions = fmt.positions(state)
    upnl = sum(fmt.f(p.get("unrealizedPnl")) for p in positions)
    realized = sum(fmt.f(x.get("closedPnl")) for x in fills)
    fees = sum(fmt.f(x.get("fee")) for x in fills)
    fund = sum(fmt.f((x.get("delta") or {}).get("usdc")) for x in funding)
    volume = sum(fmt.f(x.get("sz")) * fmt.f(x.get("px")) for x in fills)

    lines = [f"{fmt.head(label)}"]
    change = ""
    if previous_value is not None:
        delta = acct - previous_value
        rel = f" ({delta / previous_value * 100:+.2f}%)" if previous_value else ""
        change = f" · {fmt.emoji_pnl(delta)} {fmt.usd(delta, True)}{rel} vs last {'week' if period == '7d' else 'summary'}"
    lines.append(f"  Account value {fmt.usd(acct)}{change}")
    lines.append(f"  Unrealized PnL {fmt.usd(upnl, True)}")
    lines.append(
        f"  Last {period}: realized {fmt.usd(realized, True)}, fees {fmt.usd(-fees, True)}, "
        f"funding {fmt.usd(fund, True)}"
    )
    lines.append(f"  Net {period} {fmt.usd(realized - fees + fund, True)} · {len(fills)} fills, volume {fmt.usd(volume)}")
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
    db: Database, hl: HyperliquidClient, update_baseline: bool, weekly: bool = False
) -> str:
    hours, period = (168, "7d") if weekly else (24, "24h")
    parts = ["🗓 <b>Weekly summary</b>" if weekly else "📊 <b>Daily summary</b>"]
    for address, label in db.wallets():
        try:
            state, fills, funding = await asyncio.gather(
                hl.user_state(address), hl.fills_since(address, hours), hl.funding_since(address, hours)
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("Summary failed for %s: %s", address, exc)
            parts.append(f"{fmt.head(label)} could not load data: {exc}")
            continue
        key = f"{'weekly' if weekly else 'summary'}:{address}:value"
        prev = db.get_state(key)
        parts.append(summarize_wallet(label, state, fills, funding, prev, period))
        if update_baseline:
            db.set_state(key, fmt.f(state.get("marginSummary", {}).get("accountValue")))
    if len(parts) == 1:
        parts.append("No wallets configured. Add one with /addwallet.")
    return "\n\n".join(parts)
