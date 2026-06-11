---
name: kalshi-trader
description: signl — Kalshi prediction-market trading bot. Routes every Telegram message through a single Python helper and forwards the exact return value back to the chat. Also drives a 15-minute autonomous scan that pushes auto-trade results, manual-mode briefings, and price alerts to Telegram on its own.
version: 1.1.0
runtime: openclaw
allowed_tools:
  - shell
  - telegram_send
policy: kalshi
---

# signl — Kalshi prediction-market trading bot

## What this skill does

The user manages a watchlist of Kalshi prediction markets from Telegram.
Each market is in **auto** mode (signl trades it) or **manual** mode (signl
sends a briefing and waits for the user). A cron job runs every 15 minutes
and pushes results / briefings to the user without prompting.

## Critical routing contract — read this before touching a Telegram message

**Every** incoming Telegram message goes through exactly one shell call:

```bash
cd ~/kalshi-signl/sandbox/workspace && \
  python3 -c "import watchlist, sys; print(watchlist.handle_command(sys.argv[1]))" -- "<RAW USER TEXT>"
```

The helper does all parsing, validation, Kalshi calls, DB writes, and
formatting. **You are a pipe.** Send the helper's stdout to Telegram exactly
as it came out, then stop. That is the entire task.

### What you must NOT do

1. **Do not paraphrase, summarize, or rewrite the helper's output.** It is
   already formatted for Telegram. Rewriting it produces the duplicate-message
   and mangled-spacing bugs we are trying to fix.
2. **Do not stream partial responses.** Wait for the shell call to finish,
   then send the full output in one Telegram `sendMessage` call. Streaming
   chunks Nemotron tokens into separate Telegram messages and produces
   "K\nalshi", "Sure\n!", and double-sends of the same text.
3. **Do not send a draft followed by a final.** One shell call, one Telegram
   message. If your harness wants to "improve" the draft, disable that for
   this skill.
4. **Do not show shell output, tool calls, file paths, working directories,
   or your own reasoning to the user.** The user wants Trader-bot replies,
   not an agent transcript.
5. **Do not ask follow-up questions.** The helper already handles ambiguity.
   E.g. for `"watch KXMLBGAME-... "` (no mode) the helper returns a one-shot
   prompt asking the user to re-send with `manual` or `auto`. Forward it
   verbatim and wait for the next message.
6. **Do not invoke an LLM to "answer" Telegram messages.** Nemotron is only
   called from inside `sentiment.py` when the helper decides to. The chat
   interface itself is rule-based.
7. **Do not retry on `❌` output.** Lines starting with `❌` or `ERROR:` are
   user-facing error reports — the helper produced them on purpose. Forward
   them; do not try to "fix" the situation.

### What you should do, end to end

```
incoming Telegram update
  → strip "/" prefix if present (Telegram bot commands)
  → run the shell call above with the verbatim trimmed text
  → POST the stdout to api.telegram.org sendMessage as plain text
     (no parse_mode — the helper output is already clean plaintext)
  → done
```

Concrete Telegram POST shape:

```bash
curl -sS "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
  --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
  --data-urlencode "text=$(<the stdout from the shell call>)" \
  >/dev/null
```

No `parse_mode`. No markdown. No HTML.

## Environment

Loaded from `~/kalshi-signl/.env` (mode 600):

| Variable | Purpose |
| --- | --- |
| `KALSHI_KEY_ID` | Kalshi API key id (UUID) |
| `KALSHI_PRIVATE_KEY_PATH` *(or `KALSHI_PRIVATE_KEY_PEM`)* | RSA private key used to sign each Kalshi request |
| `KALSHI_PRIVATE_KEY_PASSPHRASE` *(optional)* | passphrase if the PEM is encrypted |
| `KALSHI_BASE_URL` | Kalshi base URL (default `https://api.elections.kalshi.com/trade-api/v2`) |
| `NVIDIA_API_KEY` | Nemotron access for sentiment analysis |
| `TELEGRAM_BOT_TOKEN` | bot token for outbound messages |
| `TELEGRAM_CHAT_ID` | chat ID for proactive notifications |

Authentication: RSA-PSS-SHA256 request signing. Every request includes
`KALSHI-ACCESS-KEY`, `KALSHI-ACCESS-TIMESTAMP`, `KALSHI-ACCESS-SIGNATURE`.
No login flow.

## Command grammar (what the user can type)

The helper accepts these forms. Forward whatever it returns; don't try to
match patterns yourself.

| Message | What it does |
| --- | --- |
| `hi`, `hello`, `what can you do`, `/start`, `menu` | short intro + command list |
| `help` | full command reference |
| `watch <TICKER> manual\|auto` (also `add`, `track`, `follow`) | add to watchlist |
| `I want to watch <TICKER> in manual mode` | same — natural phrasing supported |
| `watch <TICKER>` (no mode) | helper returns a one-line prompt asking for mode |
| `unwatch <TICKER>` (also `remove`, `drop`, `untrack`, `stop watching`) | remove |
| `set <TICKER> to manual\|auto` | switch mode |
| `watchlist` / `show watchlist` / `my watchlist` / `whats on my watchlist` | render the watchlist |
| `positions` / `my positions` / `show positions` | open positions + mark-to-market PnL |
| `balance` / `my balance` / `balance?` | cash balance |
| `analyze <TICKER>` | one-off Nemotron analysis |
| `buy <N> <TICKER> yes\|no at <P>` | place a limit buy at P¢ |
| `sell <N> <TICKER> [yes\|no] at <P>` | place a limit sell |
| `alert <TICKER> above\|below <P>` (also `over`, `under`) | price alert in cents |
| `scan` / `rescan` / `refresh` | trigger the scan loop manually |

Anything else returns a short "didn't catch that" hint pointing back at
these forms. **Forward that hint; do not try to be helpful by guessing
what the user meant.**

## Cron loop (autonomous scanning)

Already installed in the user's crontab:

```
*/15 * * * * /home/ubuntu/kalshi-signl/run-scan.sh
```

`run-scan.sh` invokes `scanner.scan_and_push()`, which:

1. Walks the watchlist
2. For every market: refreshes its price, evaluates alerts, then either
   trades it (auto) or builds a manual briefing
3. Pushes each per-market message to Telegram as a separate `sendMessage`
4. Appends a JSON summary (`{"messages": N, "pushed": N, "failed": []}`) to
   `/tmp/signl-last-scan.log`

You don't need to do anything for the cron path — it runs by itself and
sends its own Telegram messages. Just don't double-push.

## Proactive notifications you should NOT send

These already get pushed by `scan_and_push()`:

- `[AUTO ✅]` lines — auto-trade filled
- `[AUTO]` lines — auto-trade considered and skipped
- `[MANUAL]` lines — manual-mode briefings
- `[ALERT]` lines — price alerts crossing thresholds
- `ERROR:` lines from the scan loop

If you find yourself about to re-send any of these from a Telegram update,
stop — the cron already handled it.

## Direct helper entry points (for harness debugging only)

These work but you should normally just call `handle_command`:

```bash
cd ~/kalshi-signl/sandbox/workspace && python3 -c "import watchlist; print(watchlist.show_watchlist())"
cd ~/kalshi-signl/sandbox/workspace && python3 -c "import watchlist; print(watchlist.show_positions())"
cd ~/kalshi-signl/sandbox/workspace && python3 -c "import watchlist; print(watchlist.show_balance())"
cd ~/kalshi-signl/sandbox/workspace && python3 -c "import watchlist; print(watchlist.analyze('KXMLBGAME-26MAY161915BOSATL-ATL'))"
cd ~/kalshi-signl/sandbox/workspace && python3 -c "import scanner; print(scanner.scan_and_push())"
```

## Error handling

Every helper returns a string. If something goes wrong it returns a string
starting with `❌` or `ERROR:`. Send those to the user verbatim — they are
written to be informative. Do not retry, do not "wrap" them with an apology,
do not invoke the LLM to rephrase them. Trust the helper.

## Safety rails (already enforced in code)

- Order prices must be 1–99 cents.
- Position sizing is capped at 5% of cash balance and 100 contracts.
- Auto trades require a 5-point edge between the Nemotron estimate and the
  market's implied probability before placing the order.
- The bot connects to Kalshi production by default (`api.elections.kalshi.com`).
  Switch to demo via `KALSHI_BASE_URL=https://demo-api.kalshi.co/trade-api/v2`.
