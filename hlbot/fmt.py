"""Pure formatting helpers that turn Hyperliquid payloads into Telegram HTML."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Any, Iterable
from zoneinfo import ZoneInfo


def f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def usd(value: Any, sign: bool = False) -> str:
    v = f(value)
    prefix = ("+" if v > 0 else "-" if v < 0 else "") if sign else ("-" if v < 0 else "")
    return f"{prefix}${abs(v):,.2f}"


def num(value: Any) -> str:
    """Compact number formatting that keeps precision for small prices."""
    v = f(value)
    a = abs(v)
    if a == 0:
        return "0"
    if a >= 1000:
        s = f"{v:,.2f}"
    elif a >= 1:
        s = f"{v:,.4f}"
    else:
        s = f"{v:.6g}"
    if "." in s and "e" not in s:
        s = s.rstrip("0").rstrip(".")
    return s


def pct(value: float, sign: bool = True) -> str:
    return f"{value:+.2f}%" if sign else f"{value:.2f}%"


def side_name(side: str) -> str:
    return {"B": "BUY", "A": "SELL"}.get(side, side)


def ts(ms: Any, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(f(ms) / 1000, tz).strftime("%Y-%m-%d %H:%M:%S")


def short(address: str) -> str:
    return address[:6] + "…" + address[-4:]


def head(label: str) -> str:
    return f"<b>[{escape(label)}]</b>"


def emoji_pnl(v: float) -> str:
    return "🟢" if v > 0 else "🔴" if v < 0 else "⚪"


# -- positions -----------------------------------------------------------


def positions(state: dict) -> list[dict]:
    """Flatten ``assetPositions`` into plain dicts with only open positions."""
    out = []
    for ap in state.get("assetPositions", []) or []:
        p = ap.get("position", ap)
        if f(p.get("szi")) == 0:
            continue
        out.append(p)
    return out


def liq_distance_pct(position: dict, mid: float | None) -> float | None:
    liq = position.get("liquidationPx")
    if liq is None or not mid:
        return None
    liq_f = f(liq)
    if liq_f <= 0:
        return None
    return abs(mid - liq_f) / mid * 100


def fmt_positions(label: str, state: dict, mids: dict[str, str]) -> str:
    ps = positions(state)
    if not ps:
        return f"{head(label)} No open positions."
    lines = [f"{head(label)} Positions"]
    for p in ps:
        coin = p.get("coin", "?")
        szi = f(p.get("szi"))
        upnl = f(p.get("unrealizedPnl"))
        roe = f(p.get("returnOnEquity")) * 100
        lev = p.get("leverage") or {}
        mid = f(mids.get(coin)) or None
        dist = liq_distance_pct(p, mid)
        lines.append(
            f"\n{emoji_pnl(upnl)} <b>{escape(coin)}</b> {'LONG' if szi > 0 else 'SHORT'} "
            f"{num(abs(szi))} @ {num(p.get('entryPx'))}"
            f" ({lev.get('value', '?')}x {lev.get('type', '')})"
        )
        lines.append(
            f"   Mark {num(mid) if mid else '?'} · Value {usd(p.get('positionValue'))}"
        )
        lines.append(f"   uPnL {usd(upnl, True)} ({pct(roe)}) · Margin {usd(p.get('marginUsed'))}")
        liq = p.get("liquidationPx")
        if liq:
            dist_s = f" ({dist:.1f}% away)" if dist is not None else ""
            lines.append(f"   Liq {num(liq)}{dist_s}")
        funding = (p.get("cumFunding") or {}).get("sinceOpen")
        if funding is not None:
            # cumFunding is paid-positive; show it as a PnL number
            lines.append(f"   Funding since open {usd(-f(funding), True)}")
    return "\n".join(lines)


def fmt_pnl(label: str, state: dict) -> str:
    ps = positions(state)
    total = sum(f(p.get("unrealizedPnl")) for p in ps)
    ms = state.get("marginSummary", {})
    lines = [f"{head(label)} {emoji_pnl(total)} uPnL {usd(total, True)}"]
    for p in sorted(ps, key=lambda x: f(x.get("unrealizedPnl"))):
        u = f(p.get("unrealizedPnl"))
        lines.append(
            f"  {escape(p.get('coin', '?'))}: {usd(u, True)} ({pct(f(p.get('returnOnEquity')) * 100)})"
        )
    lines.append(f"  Perp account value {usd(ms.get('accountValue'))}")
    return "\n".join(lines)


def fmt_balance(label: str, state: dict, spot: dict | None, total: float | None = None) -> str:
    ms = state.get("marginSummary", {})
    acct = f(ms.get("accountValue"))
    used = f(ms.get("totalMarginUsed"))
    maint = f(state.get("crossMaintenanceMarginUsed"))
    lines = [f"{head(label)} Balance"]
    if total is not None:
        lines.append(f"  <b>Total account value {usd(total)}</b>")
    lines += [
        f"  Perp account value {usd(acct)}",
        f"  Margin used {usd(used)} ({used / acct * 100:.1f}%)" if acct else f"  Margin used {usd(used)}",
        f"  Maintenance margin {usd(maint)}",
        f"  Total notional {usd(ms.get('totalNtlPos'))}",
        f"  Withdrawable {usd(state.get('withdrawable'))}",
    ]
    if acct and used:
        lines.append(f"  Leverage {f(ms.get('totalNtlPos')) / acct:.2f}x")
    balances = [b for b in (spot or {}).get("balances", []) if f(b.get("total")) != 0]
    if balances:
        lines.append("  Spot:")
        for b in balances:
            lines.append(f"    {escape(b.get('coin', '?'))} {num(b.get('total'))}")
    return "\n".join(lines)


def fmt_orders(label: str, orders: list[dict]) -> str:
    if not orders:
        return f"{head(label)} No open orders."
    lines = [f"{head(label)} Open orders ({len(orders)})"]
    for o in sorted(orders, key=lambda x: (x.get("coin", ""), x.get("timestamp", 0))):
        kind = o.get("orderType") or "Limit"
        trig = ""
        if o.get("isTrigger"):
            trig = f" trigger {o.get('triggerCondition') or num(o.get('triggerPx'))}"
        sz = "full position" if o.get("isPositionTpsl") and f(o.get("sz")) == 0 else num(o.get("sz"))
        ro = " RO" if o.get("reduceOnly") else ""
        px = "market" if "Market" in kind else num(o.get("limitPx"))
        lines.append(
            f"  <b>{escape(o.get('coin', '?'))}</b> {side_name(o.get('side', ''))} {sz} "
            f"@ {px} · {escape(kind)}{escape(trig)}{ro}"
        )
    return "\n".join(lines)


def fmt_fills(label: str, fills: list[dict], tz: ZoneInfo, limit: int = 10) -> str:
    if not fills:
        return f"{head(label)} No recent fills."
    lines = [f"{head(label)} Last {min(limit, len(fills))} fills"]
    for x in fills[:limit]:
        pnl = f(x.get("closedPnl"))
        pnl_s = f" · PnL {usd(pnl, True)}" if pnl else ""
        lines.append(
            f"  {ts(x.get('time'), tz)[5:16]} <b>{escape(x.get('coin', '?'))}</b> "
            f"{escape(x.get('dir') or side_name(x.get('side', '')))} {num(x.get('sz'))} @ {num(x.get('px'))}"
            f"{pnl_s}"
        )
    return "\n".join(lines)


# -- alerts --------------------------------------------------------------


def aggregate_fills(fills: Iterable[dict]) -> dict:
    """Combine partial fills of one order into a single summary."""
    fills = list(fills)
    sz = sum(f(x.get("sz")) for x in fills)
    notional = sum(f(x.get("sz")) * f(x.get("px")) for x in fills)
    first = fills[0]
    return {
        "coin": first.get("coin"),
        "side": first.get("side"),
        "dir": first.get("dir"),
        "oid": first.get("oid"),
        "sz": sz,
        "px": notional / sz if sz else f(first.get("px")),
        "closedPnl": sum(f(x.get("closedPnl")) for x in fills),
        "fee": sum(f(x.get("fee")) for x in fills),
        "feeToken": first.get("feeToken", "USDC"),
        "startPosition": first.get("startPosition"),
        "count": len(fills),
        "time": max(f(x.get("time")) for x in fills),
        "liquidation": next((x.get("liquidation") for x in fills if x.get("liquidation")), None),
    }


def fmt_fill_alert(label: str, agg: dict) -> str:
    pnl = f(agg["closedPnl"])
    direction = agg.get("dir") or side_name(agg.get("side", ""))
    icon = "💀" if agg.get("liquidation") else "✅"
    lines = [
        f"{icon} {head(label)} <b>Filled</b> {escape(agg.get('coin') or '?')} {escape(direction)}",
        f"Size {num(agg['sz'])} @ {num(agg['px'])} (≈{usd(agg['sz'] * agg['px'])})",
    ]
    if agg.get("count", 1) > 1:
        lines[-1] += f" · {agg['count']} partial fills"
    if pnl:
        lines.append(f"Realized PnL {emoji_pnl(pnl)} {usd(pnl, True)}")
    fee = f(agg.get("fee"))
    if fee:
        lines.append(f"Fee {num(fee)} {escape(str(agg.get('feeToken') or ''))}")
    if agg.get("liquidation"):
        lines.append("<b>This fill was a LIQUIDATION.</b>")
    return "\n".join(lines)


ORDER_STATUS_TEXT = {
    "triggered": ("🎯", "Trigger order triggered"),
    "canceled": ("✖️", "Order cancelled"),
    "rejected": ("⛔", "Order rejected"),
    "marginCanceled": ("⚠️", "Order cancelled: insufficient margin"),
    "reduceOnlyCanceled": ("✖️", "Reduce-only order cancelled"),
    "liquidatedCanceled": ("💀", "Order cancelled by liquidation"),
    "selfTradeCanceled": ("✖️", "Order cancelled: self-trade"),
    "siblingFilledCanceled": ("✖️", "TP/SL cancelled: sibling order filled"),
    "openInterestCapCanceled": ("✖️", "Order cancelled: open interest cap"),
    "scheduledCancel": ("✖️", "Order cancelled by scheduled cancel"),
    "vaultWithdrawalCanceled": ("✖️", "Order cancelled: vault withdrawal"),
    "delistedCanceled": ("✖️", "Order cancelled: asset delisted"),
}

# Statuses that never produce an order alert (fills are reported separately).
QUIET_ORDER_STATUSES = {"open", "filled"}


def fmt_order_alert(label: str, update: dict, known: dict | None) -> str:
    order = update.get("order", {})
    status = update.get("status", "?")
    icon, text = ORDER_STATUS_TEXT.get(status, ("ℹ️", f"Order {status}"))
    kind = (known or {}).get("orderType")
    if status == "triggered" and kind:
        low = kind.lower()
        if "take profit" in low:
            icon, text = "🎯", "Take profit triggered"
        elif "stop" in low:
            icon, text = "🛑", "Stop loss triggered"
    sz = f(order.get("origSz")) or f(order.get("sz"))
    px = (known or {}).get("triggerPx") if status == "triggered" else order.get("limitPx")
    lines = [
        f"{icon} {head(label)} <b>{escape(text)}</b>",
        f"{escape(order.get('coin', '?'))} {side_name(order.get('side', ''))} {num(sz)}"
        + (f" @ {num(px)}" if px else "")
        + (f" · {escape(kind)}" if kind else ""),
    ]
    return "\n".join(lines)


def fmt_funding_alert(label: str, funding: dict) -> str:
    amount = f(funding.get("usdc"))
    rate = f(funding.get("fundingRate")) * 100
    verb = "received" if amount > 0 else "paid"
    return (
        f"💸 {head(label)} Funding {verb} on {escape(funding.get('coin', '?'))}: "
        f"{usd(amount, True)} (rate {rate:+.4f}%, size {num(funding.get('szi'))})"
    )


def fmt_liquidation_event(label: str, liq: dict) -> str:
    return (
        f"💀💀 {head(label)} <b>LIQUIDATION</b>\n"
        f"Notional liquidated {usd(liq.get('liquidated_ntl_pos'))}\n"
        f"Account value at liquidation {usd(liq.get('liquidated_account_value'))}"
    )


def fmt_liq_warning(label: str, p: dict, mid: float, dist: float, critical: bool) -> str:
    szi = f(p.get("szi"))
    icon = "🚨" if critical else "⚠️"
    return (
        f"{icon} {head(label)} <b>{escape(p.get('coin', '?'))} {'LONG' if szi > 0 else 'SHORT'} "
        f"is {dist:.2f}% from liquidation</b>\n"
        f"Mark {num(mid)} · Liq {num(p.get('liquidationPx'))} · Entry {num(p.get('entryPx'))}\n"
        f"uPnL {usd(p.get('unrealizedPnl'), True)} · Margin {usd(p.get('marginUsed'))}"
    )


def fmt_liq_recovered(label: str, coin: str, dist: float) -> str:
    return f"✅ {head(label)} {escape(coin)} is back to {dist:.1f}% from liquidation."


def fmt_pnl_alert(label: str, p: dict, reason: str) -> str:
    u = f(p.get("unrealizedPnl"))
    roe = f(p.get("returnOnEquity")) * 100
    szi = f(p.get("szi"))
    return (
        f"{emoji_pnl(u)} {head(label)} <b>{escape(p.get('coin', '?'))} "
        f"{'LONG' if szi > 0 else 'SHORT'}</b> {escape(reason)}\n"
        f"uPnL {usd(u, True)} ({pct(roe)}) · Size {num(abs(szi))} @ {num(p.get('entryPx'))}"
    )
