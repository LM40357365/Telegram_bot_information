# Hyperliquid Telegram alert bot

A **read-only** Telegram bot that watches one or more Hyperliquid wallets and pushes alerts to your own chat. It only uses public wallet addresses and the public Hyperliquid info API, so it can't place, cancel or move anything, and it never needs a private key.

## What it does

By default you get full fills, liquidation alerts, and daily and weekly summaries (with funding per coin). TP/SL, cancel, PnL and per-payment funding alerts can be switched on with `/alerts`.

**Real-time alerts** (WebSocket, one connection per wallet, auto-reconnect)
- ✅ **Order filled**: sent once the order is completely filled, with coin, direction, size, average price, realized PnL and fee (all partial fills combined). Turn on `partial_fills` to get every partial fill as it happens.
- 🎯🛑 **TP/SL triggered**, and ✖️ **order cancelled or rejected** (including margin cancels and liquidation cancels).
- 💀 **Liquidation** events, always sent even if other alerts are off.
- 💸 **Funding payments** above a minimum amount.

**Monitored every 30s** (REST)
- ⚠️ **Liquidation distance**: a warning when the mark price comes within `liq_pct` % of your liquidation price, a 🚨 critical alert at half that, and an all-clear once it's safe again.
- 🟢🔴 **PnL thresholds**: an alert every time a position's uPnL crosses a multiple of `pnl_usd` (e.g. ±$500, ±$1,000) or its ROE crosses a multiple of `pnl_pct` (e.g. ±10%, ±20%).
- 📊 **Daily summary** at a set time: account value and change, 24h realized PnL, fees, funding and open positions.
- 🗓 **Weekly summary** (Monday 08:00 by default) with the same figures over 7 days.

**Commands**

| Command | What it shows |
| --- | --- |
| `/positions` | Open positions, leverage, uPnL, liquidation price and distance |
| `/pnl` | Unrealized PnL per position and in total |
| `/orders` | Open orders, including TP/SL triggers |
| `/balance` | Account value, margin use, leverage, spot balances |
| `/fills [n]` | Last n fills (default 10) |
| `/summary [week]` | The daily (or weekly) summary right now |
| `/alerts` | Show settings; `/alerts <name> <value>` to change one |
| `/wallets`, `/addwallet 0x… label`, `/removewallet label` | Manage watched wallets (subaccounts, vaults) |
| `/status` | WebSocket and API health |
| `/kntq` | Kinetiq digest for the last 7 full days (see below) |
| `/lighter` | Lighter digest for the last 7 full days (see below) |
| `/pump` | Pump digest for the last 7 full days, focused on PUMP buybacks (see below) |
| `/vvv` | Venice digest for the last 7 full days, focused on VVV burns (see below) |

Add a wallet label to any snapshot command to see only that wallet, e.g. `/positions main`.

Alert settings (`/alerts`):

| Name | Default | Meaning |
| --- | --- | --- |
| `fills`, `liq` | on | Full-fill alerts, liquidation warnings |
| `partial_fills`, `orders`, `pnl`, `funding` | off | Partial fills, TP/SL/cancel/reject, PnL thresholds, every funding payment (summaries always include funding per coin) |
| `liq_pct` | 10 | Warn when price is within this % of liquidation |
| `pnl_usd` | 500 | uPnL step in USD (0 = off) |
| `pnl_pct` | 10 | ROE step in % (0 = off) |
| `funding_min` | 1 | Only alert funding payments of at least this many USD |
| `summary` | 08:00 | Daily summary time in `TIMEZONE`, or `off` |
| `weekly` | mon 08:00 | Weekly summary day and time, or `off` |

Settings and already-sent alerts are stored in SQLite, so you don't get duplicate alerts after a restart or reconnect.

## Kinetiq weekly digest

Every Monday at 09:00 Amsterdam time the bot sends a Kinetiq (KNTQ / kHYPE) summary of the previous week (Monday to Sunday, UTC). `/kntq` shows it on demand.

- KNTQ price and 7-day move, market cap, FDV, 24h volume
- Burns all time and this week, Kinetiq's buybacks on HyperCore (KNTQ, USD spent, average price), the Elysium sequencer's share, and which Elysium apps bought, burned or locked KNTQ
- sKNTQ staked and its weekly change, kHYPE TVL, holders and APY
- Fees from DefiLlama
- New blog posts and posts in the official announcements channel, with proposals (KIPs), launches and roadmap items listed separately

Data comes from the public endpoints the [kinetiq.xyz/kntq](https://kinetiq.xyz/kntq) page uses, plus kinetiq.xyz/blog, t.me/s/kinetiq_announcements and DefiLlama. No keys needed. If a source is down, only its section is left out and the message says which. Change the time with `KINETIQ_DIGEST` (e.g. `fri 18:00`, or `off`) and `KINETIQ_DIGEST_TZ`.

## Lighter weekly digest and alerts

Every Monday at 09:00 Amsterdam time the bot sends a Lighter summary of the previous week (Monday to Sunday, UTC), each figure compared with the week before. `/lighter` shows it on demand (it takes about a minute, because it reads every buyback fill).

- **LIT buybacks**: LIT the treasury (account 0) bought on LIT/USDC, USD spent, average price, share of total and circulating supply, yearly pace, buybacks as a share of revenue, and the treasury's LIT balance (burned after each quarter)
- **Trading**: volume, daily average, busiest and quietest day, open interest (one side), volume / OI
- **TVL and flows**: TVL and its weekly change, deposits, withdrawals and net flow
- **Fees and revenue** from DefiLlama, and the fee rate in bps of volume
- **LIT**: price, average buyback price, market cap, FDV
- **Stood out this week**: days with unusual volume, large net withdrawals or no buybacks

**Alerts.** Every 3 hours the bot checks Lighter and messages you (once per day per alert) when daily volume is 2x or more, or 0.4x or less, the 30-day median; open interest moves 25% in a day; TVL falls 10% or jumps 15% in 24h; net withdrawals in a day exceed 3% of TVL; LIT moves 15% in 24h; the treasury has not bought LIT for 24 hours; or the treasury's LIT balance falls (usually the quarterly burn).

Data comes from Lighter's public API (mainnet.zklighter.elliot.ai) and DefiLlama. No keys needed. Settings: `LIGHTER_DIGEST` (e.g. `fri 18:00`, or `off`), `LIGHTER_DIGEST_TZ`, and `LIGHTER_ALERT_HOURS` (`0` turns alerts off).

## Pump weekly digest and alerts

Every Monday at 09:00 Amsterdam time the bot sends a Pump (pump.fun, PUMP) summary of the previous week, each figure compared with the week before. `/pump` shows it on demand.

- **PUMP buybacks and burns**: from Pump's own table on [pump.fun/pump-token](https://pump.fun/pump-token): USD spent, daily average, biggest day, last 4 weeks, exact PUMP bought, SOL spent and number of buyback transactions, share of the 1T original and of circulating supply, average buyback price, yearly pace, buybacks as a share of revenue against the 50% target, all-time buybacks, PUMP's on-chain supply and how much has been burned since launch, and the on-chain burn this week (once the bot has stored a week of supply readings)
- **Revenue and fees**, split between the pump.fun launchpad and PumpSwap
- **Trading volume** on the launchpad and PumpSwap, and TVL
- **PUMP**: price and weekly move, market cap, buybacks as a share of market cap
- **Stood out this week**: days with no buybacks, or buybacks or revenue far from the 30-day median

**Alerts.** Every 3 hours (once per day per alert): no buybacks on a day; a full day where less than 45% of revenue went to buybacks; buybacks or revenue 2x or more, or 0.4x / 0.5x or less, the 30-day median; PUMP moves 15% from yesterday's close; PumpSwap TVL falls 15% in 24h; PUMP's on-chain supply goes up (new tokens minted).

Data: pump.fun/pump-token (daily buybacks, PUMP bought, revenue, circulating supply, market cap), DefiLlama (fees, revenue by product, volume, TVL; its holders revenue is the buyback fallback if pump.fun can't be read), Hyperliquid (PUMP price) and Solana's public RPC (PUMP supply). No keys needed. Settings: `PUMP_DIGEST`, `PUMP_DIGEST_TZ`, `PUMP_ALERT_HOURS` (`0` = off).


## Venice (VVV) weekly digest and alerts

Every Monday at 09:00 Amsterdam time the bot sends a Venice summary of the previous week, each figure compared with the week before. `/vvv` shows it on demand.

- **VVV buy-and-burn**: VVV burned this week (exact, on-chain) and its USD value, share of supply and circulating supply, last 4 weeks, daily average, biggest day, burns vs the VVV emitted to stakers and the week's net supply change, this month's burns vs last month's (from Venice), and total burned
- **Staking & DIEM**: staked VVV and APR, VVV locked to mint DIEM and DIEM supply vs its target, daily emissions
- **VVV**: price and weekly move, market cap, circulating vs total supply, burns at this week's pace as a share of circulating supply

**Alerts.** Every 3 hours (once per event): a burn of 5,000 VVV or more since the last check (the monthly discretionary burn); a full day with no burns; VVV moves 15% from yesterday's close; staked VVV falls 3% or more in 24h.

Data: Venice's own token API (the numbers on [venice.ai/token](https://venice.ai/token)), Base's public RPC (the zero address's VVV balance, where burns go, read at each week boundary), DefiLlama (USD burned per day) and Hyperliquid (VVV price). No keys needed. Settings: `VENICE_DIGEST`, `VENICE_DIGEST_TZ`, `VENICE_ALERT_HOURS` (`0` = off).

## Security

- The bot only answers the chat ID in `TELEGRAM_CHAT_ID`. Messages from anyone else are ignored and logged.
- Only **public addresses** are used. The bot refuses anything that looks like a private key, in config and in `/addwallet`.
- Keep `.env` out of git (it's in `.gitignore`). Your bot token is the only secret.

## Setup

1. **Create the bot**: in Telegram, talk to [@BotFather](https://t.me/BotFather), send `/newbot`, and copy the token.
2. **Find your chat ID**: message [@userinfobot](https://t.me/userinfobot) and copy the `Id`. (Or start the bot with any chat ID, message it, and the log shows `Ignoring message from unauthorized chat id …` with your ID.)
3. **Configure**:
   ```bash
   cp .env.example .env
   # edit .env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, HL_WALLETS
   ```
   `HL_WALLETS` takes `label=0x…` pairs separated by commas, e.g. `main=0xabc…,sub=0xdef…`.
4. **Run locally**:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   python -m hlbot
   ```
   Then send `/start` to your bot.

## Deploy (24/7)

The bot only makes outbound connections (Telegram long polling and the Hyperliquid API), so it needs no open ports or domain. Any small always-on machine works. Keep **exactly one** instance running: two instances using the same bot token conflict.

### Docker on a VPS (Hetzner, DigitalOcean, etc., about $4–6/month)

```bash
git clone <this repo> && cd hyperliquid-telegram-bot
cp .env.example .env && nano .env
docker compose up -d --build
docker compose logs -f
```

`restart: unless-stopped` brings it back after crashes and reboots. The database lives in `./data`. To update: `git pull && docker compose up -d --build`.

### Fly.io

```bash
fly launch --no-deploy --copy-config     # choose an app name, keep the Dockerfile
fly volumes create bot_data --size 1 --region ams
fly secrets set TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... HL_WALLETS="main=0x..."
fly deploy
fly scale count 1
fly logs
```

Optional settings like `TIMEZONE` or `LIQ_WARN_PCT` can go under `[env]` in `fly.toml` or in `fly secrets set`.

### Railway

1. New project → Deploy from GitHub repo → pick this repo (it builds the Dockerfile).
2. In **Variables**, add `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `HL_WALLETS` and optionally `TIMEZONE`.
3. Add a **Volume** mounted at `/data` so settings survive redeploys.
4. Make sure there's 1 replica.

## Configuration reference

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | yes | | From @BotFather |
| `TELEGRAM_CHAT_ID` | yes | | Only this chat can use the bot |
| `HL_WALLETS` | no | | `label=0x…` comma-separated. You can also use `/addwallet` |
| `HL_TESTNET` | no | `false` | Use the Hyperliquid testnet |
| `DB_PATH` | no | `./data/bot.db` | SQLite file |
| `TIMEZONE` | no | `UTC` | IANA name, e.g. `Europe/Amsterdam` |
| `KINETIQ_DIGEST` | no | `mon 09:00` | Kinetiq weekly digest day and time, or `off` |
| `KINETIQ_DIGEST_TZ` | no | `Europe/Amsterdam` | Time zone for `KINETIQ_DIGEST` |
| `LIGHTER_DIGEST` | no | `mon 09:00` | Lighter weekly digest day and time, or `off` |
| `LIGHTER_DIGEST_TZ` | no | `Europe/Amsterdam` | Time zone for `LIGHTER_DIGEST` |
| `LIGHTER_ALERT_HOURS` | no | `3` | How often to check Lighter for abnormal moves, `0` = off |
| `PUMP_DIGEST` | no | `mon 09:00` | Pump weekly digest day and time, or `off` |
| `PUMP_DIGEST_TZ` | no | `Europe/Amsterdam` | Time zone for `PUMP_DIGEST` |
| `PUMP_ALERT_HOURS` | no | `3` | How often to check Pump for abnormal moves, `0` = off |
| `VENICE_DIGEST` | no | `mon 09:00` | Venice weekly digest day and time, or `off` |
| `VENICE_DIGEST_TZ` | no | `Europe/Amsterdam` | Time zone for `VENICE_DIGEST` |
| `VENICE_ALERT_HOURS` | no | `3` | How often to check Venice for big burns and abnormal moves, `0` = off |
| `LIQ_WARN_PCT`, `PNL_STEP_USD`, `PNL_STEP_PCT`, `FUNDING_MIN_USD`, `DAILY_SUMMARY_TIME`, `WEEKLY_SUMMARY` | no | 10, 500, 10, 1, 08:00, mon 08:00 | Starting values. `/alerts` overrides them |
| `MONITOR_INTERVAL` | no | `30` | Seconds between liquidation/PnL checks (min 5) |
| `LOG_LEVEL` | no | `INFO` | |

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Layout:

```
hlbot/
  __main__.py   entry point
  config.py     env parsing and validation
  db.py         SQLite: wallets, settings, dedup, monitor state
  hl.py         read-only Hyperliquid client (SDK Info only)
  ws.py         WebSocket listener with reconnect, one per wallet
  alerts.py     fill/order/funding/liquidation alerts with dedup and batching
  monitor.py    liquidation-distance and PnL threshold checks
  summary.py    daily summary
  fmt.py        message formatting
  bot.py        Telegram commands and wiring
```

Notes:
- Positions, orders and prices are read from every perp dex, including builder-deployed (HIP-3) markets such as `xyz:MSTR` on trade.xyz.
- Liquidation distance uses the mid price from `allMids`, which tracks the mark price closely but isn't identical.
- Alerts use hysteresis so a price hovering around a threshold doesn't spam you.
