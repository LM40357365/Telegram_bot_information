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
        change = f" · {fmt.emoji_pnl(delta)} {fmt.usd(delta, True)}{rel} vs last summary"
    lines.append(f"  Account value {fmt.usd(acct)}{change}")
    lines.append(f"  Unrealized PnL {fmt.usd(upnl, True)}")
    lines.append(
        f"  Last 24h: realized {fmt.usd(realized, True)}, fees {fmt.usd(-fees, True)}, "
        f"funding {fmt.usd(fund, True)}"
    )
    lines.append(f"  Net 24h {fmt.usd(realized - fees + fund, True)} · {len(fills)} fills, volume {fmt.usd(volume)}")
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


async def build_summary(db: Database, hl: HyperliquidClient, update_baseline: bool) -> str:
    parts = ["📊 <b>Daily summary</b>"]
    for address, label in db.wallets():
        try:
            state, fills, funding = await asyncio.gather(
                hl.user_state(address), hl.fills_since(address, 24), hl.funding_since(address, 24)
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("Summary failed for %s: %s", address, exc)
            parts.append(f"{fmt.head(label)} could not load data: {exc}")
            continue
        key = f"summary:{address}:value"
        prev = db.get_state(key)
        parts.append(summarize_wallet(label, state, fills, funding, prev))
        if update_baseline:
            db.set_state(key, fmt.f(state.get("marginSummary", {}).get("accountValue")))
    if len(parts) == 1:
        parts.append("No wallets configured. Add one with /addwallet.")
    return "\n\n".join(parts)
