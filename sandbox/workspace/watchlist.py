"""User-facing command handlers for the signl Telegram interface.

Every function returns a string ready to be relayed to Telegram. Errors are
returned as ``"ERROR: ..."`` strings rather than raised so the OpenClaw skill
can forward them verbatim.
"""

from __future__ import annotations

import json
import re
from typing import Any

import db
import kalshi_client as kc
import scanner
import sentiment


def _ok(msg: str) -> str:
    """Format a success message with a check-mark prefix."""
    return f"✅ {msg}"


def _err(msg: str) -> str:
    """Format an error message; prepends ``ERROR:`` if not already present."""
    if msg.startswith("ERROR:") or msg.startswith("❌"):
        return msg
    return f"❌ {msg}"


def greeting() -> str:
    """Static intro shown for /start, 'hi', 'what can you do', etc."""
    return (
        "signl — Kalshi trading bot.\n"
        "\n"
        "Common commands:\n"
        "  watchlist          — show what I'm tracking\n"
        "  balance            — current Kalshi balance\n"
        "  positions          — open positions and P&L\n"
        "  analyze <TICKER>   — Nemotron sentiment + recommendation\n"
        "  watch <TICKER> manual   — track a market, brief you on each scan\n"
        "  watch <TICKER> auto     — track a market and let me trade it\n"
        "  buy 5 <TICKER> yes at 52   — place a limit buy at 52¢\n"
        "  alert <TICKER> above 65    — notify when YES crosses 65¢\n"
        "  help               — full command list"
    )


def help_text() -> str:
    """Return the user-facing command reference."""
    return (
        "signl commands:\n"
        "  watch <TICKER> manual|auto      add to watchlist\n"
        "  unwatch <TICKER>                remove from watchlist\n"
        "  set <TICKER> to manual|auto     switch mode\n"
        "  watchlist                       show what I'm tracking\n"
        "  positions                       open positions and P&L\n"
        "  balance                         Kalshi balance\n"
        "  analyze <TICKER>                Nemotron analysis\n"
        "  buy <N> <TICKER> yes|no at <P>  place a limit buy at P¢\n"
        "  sell <N> <TICKER> [yes|no] at <P>   place a limit sell\n"
        "  alert <TICKER> above|below <P>  price alert in cents\n"
        "  scan                            run a watchlist scan now\n"
        "  help                            this list"
    )


def add_market(ticker: str, mode: str) -> str:
    """Validate that ``ticker`` exists on Kalshi, then add it to the watchlist."""
    ticker = (ticker or "").strip().upper()
    mode = (mode or "").strip().lower()
    if not ticker:
        return _err("ticker is required")
    if mode not in {"auto", "manual"}:
        return _err("mode must be 'auto' or 'manual'")
    try:
        market = kc.get_market(ticker)
    except kc.KalshiAPIError as exc:
        return _err(f"could not validate {ticker} with Kalshi: {exc}")
    result = db.add_to_watchlist(ticker, mode)
    if result.startswith("ERROR"):
        return _err(result)
    return _ok(
        f"{result}\n{market.get('title', '(no title)')}\n"
        f"YES bid {market.get('yes_bid')}¢ / ask {market.get('yes_ask')}¢"
    )


def remove_market(ticker: str) -> str:
    """Remove a ticker from the watchlist (soft delete)."""
    result = db.remove_from_watchlist(ticker)
    if result.startswith("ERROR") or "not on" in result:
        return _err(result)
    return _ok(result)


def switch_mode(ticker: str, mode: str) -> str:
    """Flip a watchlist entry between auto and manual."""
    result = db.update_mode(ticker, mode)
    if result.startswith("ERROR") or "not on" in result:
        return _err(result)
    return _ok(result)


def show_watchlist() -> str:
    """Render the watchlist as a fixed-width table."""
    return scanner.format_watchlist()


def show_positions() -> str:
    """List open positions with marked-to-market PnL."""
    positions = db.get_positions()
    if isinstance(positions, str):
        return _err(positions)
    if not positions:
        return "no open positions."

    lines = ["Open positions:"]
    total_pnl = 0
    for p in positions:
        ticker = p["ticker"]
        side = p["side"].upper()
        n = p["num_contracts"]
        entry = p["entry_price"]
        current = p["current_price"]
        if current is None:
            try:
                m = kc.get_market(ticker)
                current = (
                    m.get("yes_ask")
                    if side == "YES"
                    else m.get("no_ask")
                )
                if current is None:
                    current = m.get("last_price")
            except kc.KalshiAPIError:
                current = None
        if current is not None:
            pnl = (int(current) - int(entry)) * int(n)
            total_pnl += pnl
            pnl_str = f"{pnl:+d}¢"
        else:
            pnl_str = "n/a"
            current = "?"
        lines.append(
            f"  {ticker} {n}× {side} @ {entry}¢  →  now {current}¢   pnl {pnl_str}"
        )
    lines.append(f"\ntotal mark-to-market pnl: {total_pnl:+d}¢")
    return "\n".join(lines)


def manual_buy(ticker: str, side: str, contracts: int, price_cents: int) -> str:
    """Place a buy order from a user Telegram command."""
    ticker = (ticker or "").strip().upper()
    side = (side or "").strip().lower()
    try:
        contracts = int(contracts)
        price_cents = int(price_cents)
    except (TypeError, ValueError):
        return _err("contracts and price must be integers")
    if side not in {"yes", "no"}:
        return _err("side must be 'yes' or 'no'")
    if contracts <= 0:
        return _err("contracts must be > 0")
    if not 1 <= price_cents <= 99:
        return _err("price must be between 1 and 99 cents")
    try:
        order = kc.place_order(
            ticker=ticker,
            side=side,
            action="buy",
            contracts=contracts,
            price_cents=price_cents,
        )
    except kc.KalshiAPIError as exc:
        return _err(f"order rejected: {exc}")
    db.log_trade(
        ticker=ticker,
        action="buy",
        side=side,
        contracts=contracts,
        price=price_cents,
        reason="manual: user command",
    )
    db.upsert_position(
        ticker=ticker,
        side=side,
        num_contracts=contracts,
        entry_price=price_cents,
        current_price=price_cents,
    )
    return _ok(
        f"BUY {contracts} {ticker} {side.upper()} @ {price_cents}¢  "
        f"(order {order.get('order_id')})"
    )


def manual_sell(
    ticker: str,
    contracts: int,
    price_cents: int,
    side: str | None = None,
) -> str:
    """Place a sell order. ``side`` defaults to the side of the open position."""
    ticker = (ticker or "").strip().upper()
    try:
        contracts = int(contracts)
        price_cents = int(price_cents)
    except (TypeError, ValueError):
        return _err("contracts and price must be integers")
    if contracts <= 0:
        return _err("contracts must be > 0")
    if not 1 <= price_cents <= 99:
        return _err("price must be between 1 and 99 cents")
    chosen_side = (side or "").strip().lower() or None
    if chosen_side is None:
        pos = db.get_position(ticker)
        if isinstance(pos, dict):
            chosen_side = pos["side"]
        else:
            chosen_side = "yes"
    if chosen_side not in {"yes", "no"}:
        return _err("side must be 'yes' or 'no'")
    try:
        order = kc.place_order(
            ticker=ticker,
            side=chosen_side,
            action="sell",
            contracts=contracts,
            price_cents=price_cents,
        )
    except kc.KalshiAPIError as exc:
        return _err(f"sell rejected: {exc}")
    db.log_trade(
        ticker=ticker,
        action="sell",
        side=chosen_side,
        contracts=contracts,
        price=price_cents,
        reason="manual: user command",
    )
    db.close_position(ticker=ticker, side=chosen_side, exit_price=price_cents)
    return _ok(
        f"SELL {contracts} {ticker} {chosen_side.upper()} @ {price_cents}¢  "
        f"(order {order.get('order_id')})"
    )


def set_alert(ticker: str, alert_type: str, threshold: int) -> str:
    """Register a price alert (above/below)."""
    alert_type = (alert_type or "").strip().lower()
    if alert_type in {"above", "price_above"}:
        alert_type = "price_above"
    elif alert_type in {"below", "price_below"}:
        alert_type = "price_below"
    else:
        return _err("alert_type must be 'above' or 'below'")
    result = db.add_alert(ticker, alert_type, threshold)
    if result.startswith("ERROR"):
        return _err(result)
    return _ok(result)


def show_balance() -> str:
    """Fetch the user's current Kalshi balance."""
    try:
        b = kc.get_balance()
    except kc.KalshiAPIError as exc:
        return _err(f"could not fetch balance: {exc}")
    cents = b.get("balance_cents") or 0
    return f"Kalshi balance: ${cents/100:,.2f} ({cents}¢)"


def analyze(ticker: str) -> str:
    """Run a full sentiment analysis and format it for Telegram."""
    if not ticker:
        return _err("ticker is required")
    data = sentiment.get_full_analysis(ticker)
    if isinstance(data, dict) and data.get("error"):
        return _err(data["error"])
    s = data.get("sentiment") or {}
    title = data.get("title") or ticker
    yes_ask = data.get("yes_ask")
    yes_bid = data.get("yes_bid")
    prob = s.get("probability")
    conf = s.get("confidence", "?")
    action = s.get("recommended_action", "hold")
    reasoning = s.get("reasoning", "")
    factors = s.get("key_factors") or []
    factor_lines = "\n".join(f"  • {f}" for f in factors) if factors else "  (none)"
    return (
        f"Analysis — {ticker.upper()}\n"
        f"{title}\n"
        f"YES: {yes_bid}¢ bid / {yes_ask}¢ ask\n"
        f"signl: {prob}% (conf {conf})\n"
        f"action: {action}\n"
        f"factors:\n{factor_lines}\n"
        f"{reasoning}"
    )


def trigger_scan() -> str:
    """Run :func:`scanner.scan_all` once and return a concatenated report."""
    messages = scanner.scan_all()
    if not messages:
        return "scan ran but produced no output"
    return "\n\n".join(messages)


def help_text() -> str:
    """Return the user-facing command reference."""
    return (
        "*signl commands*\n"
        "  add <TICKER> auto|manual\n"
        "  remove <TICKER>\n"
        "  set <TICKER> to auto|manual\n"
        "  watchlist\n"
        "  positions\n"
        "  balance\n"
        "  analyze <TICKER>\n"
        "  buy <N> <TICKER> yes|no at <price>\n"
        "  sell <N> <TICKER> [yes|no] at <price>\n"
        "  alert <TICKER> above|below <price>\n"
        "  scan\n"
        "  help"
    )


# Ticker fragment used throughout the regex patterns below. Allows
# alphanumerics, hyphens, underscores, slashes, and dots — i.e. every char
# Kalshi uses in a market ticker (e.g. KXMLBGAME-26MAY161915BOSATL-ATL).
_TKR = r"[A-Za-z0-9\-_/.]+"

_CMD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Greetings / intro
    (
        re.compile(
            r"^\s*(?:start|hi|hello|hey|yo|sup|hola|"
            r"what\s+can\s+you\s+do(?:\s+for\s+me)?(?:\?)?|"
            r"what\s+do\s+you\s+do(?:\?)?|menu|commands|"
            r"who\s+are\s+you(?:\?)?)\s*$",
            re.I,
        ),
        "greeting",
    ),
    (re.compile(r"^\s*help\s*$", re.I), "help"),

    # Watchlist add — `add`, `watch`, `track`, `follow`, plus natural variants
    (
        re.compile(
            rf"^\s*(?:add|watch|track|follow)\s+(?P<ticker>{_TKR})"
            r"(?:\s+(?:in|as|on))?\s+(?P<mode>auto|manual)"
            r"(?:\s+(?:mode|trade|trading))?\s*$",
            re.I,
        ),
        "add",
    ),
    # "I want to watch X [as|in] manual [mode]" / "I'd like to watch X auto"
    (
        re.compile(
            rf"^\s*i(?:'d)?\s+(?:want|like|need|wanna|wish|prefer)\s+"
            r"(?:to\s+)?(?:add|watch|track|follow)\s+"
            rf"(?:the\s+)?(?P<ticker>{_TKR})(?:\s+market)?"
            r"(?:\s+(?:in|as|on))?\s+(?P<mode>auto|manual)"
            r"(?:\s+(?:mode|trade|trading))?\s*$",
            re.I,
        ),
        "add",
    ),
    # Bare "watch X" (no mode) — politely ask for the mode in one shot
    (
        re.compile(rf"^\s*(?:add|watch|track|follow)\s+(?P<ticker>{_TKR})\s*$", re.I),
        "watch_no_mode",
    ),
    # "I want to watch X" without mode
    (
        re.compile(
            rf"^\s*i(?:'d)?\s+(?:want|like|need|wanna|wish|prefer)\s+"
            r"(?:to\s+)?(?:add|watch|track|follow)\s+"
            rf"(?:the\s+)?(?P<ticker>{_TKR})(?:\s+market)?\s*$",
            re.I,
        ),
        "watch_no_mode",
    ),

    # Remove
    (
        re.compile(rf"^\s*(?:remove|unwatch|untrack|drop|stop\s+watching)\s+(?P<ticker>{_TKR})\s*$", re.I),
        "remove",
    ),

    # Mode switch
    (
        re.compile(
            rf"^\s*(?:set|switch|change)\s+(?P<ticker>{_TKR})"
            r"(?:\s+to)?\s+(?P<mode>auto|manual)(?:\s+(?:mode|trade|trading))?\s*$",
            re.I,
        ),
        "set_mode",
    ),

    # Listing
    (re.compile(r"^\s*(?:show\s+(?:my\s+)?|list\s+(?:my\s+)?|my\s+|what'?s?\s+on\s+my\s+)?watch\s*list\s*\??$", re.I), "watchlist"),
    (re.compile(r"^\s*(?:show\s+(?:my\s+)?|list\s+(?:my\s+)?|my\s+)?positions?\s*\??$", re.I), "positions"),
    (re.compile(r"^\s*(?:show\s+(?:my\s+)?|my\s+|what'?s?\s+my\s+)?balance\s*\??$", re.I), "balance"),

    # Analysis
    (
        re.compile(rf"^\s*(?:analyze|analysis|analyse)\s+(?P<ticker>{_TKR})\s*$", re.I),
        "analyze",
    ),

    # Scan
    (re.compile(r"^\s*(?:scan|rescan|refresh)\s*$", re.I), "scan"),

    # Buy
    (
        re.compile(
            rf"^\s*buy\s+(?P<n>\d+)\s+(?P<ticker>{_TKR})\s+"
            r"(?P<side>yes|no)\s+at\s+(?P<price>\d+)\s*¢?\s*$",
            re.I,
        ),
        "buy",
    ),
    # Sell — side optional
    (
        re.compile(
            rf"^\s*sell\s+(?P<n>\d+)\s+(?P<ticker>{_TKR})"
            r"(?:\s+(?P<side>yes|no))?\s+at\s+(?P<price>\d+)\s*¢?\s*$",
            re.I,
        ),
        "sell",
    ),

    # Alerts
    (
        re.compile(
            rf"^\s*alert(?:\s+me)?(?:\s+(?:on|for))?\s+(?P<ticker>{_TKR})\s+"
            r"(?:goes\s+|crosses\s+|hits\s+)?(?P<direction>above|below|over|under)\s+(?P<price>\d+)\s*¢?\s*$",
            re.I,
        ),
        "alert",
    ),
]


def handle_command(message: str) -> str:
    """Parse a free-form Telegram message and dispatch to the right handler."""
    if not message or not isinstance(message, str):
        return _err("empty message")
    text = message.strip()
    if text.startswith("/"):
        text = text[1:]
    for pattern, kind in _CMD_PATTERNS:
        match = pattern.match(text)
        if not match:
            continue
        try:
            if kind == "greeting":
                return greeting()
            if kind == "help":
                return help_text()
            if kind == "add":
                return add_market(match.group("ticker"), match.group("mode"))
            if kind == "watch_no_mode":
                ticker = match.group("ticker").upper()
                return (
                    f"how should I watch {ticker}? Reply:\n"
                    f"  watch {ticker} manual   — brief you, you trade\n"
                    f"  watch {ticker} auto     — I trade for you"
                )
            if kind == "remove":
                return remove_market(match.group("ticker"))
            if kind == "set_mode":
                return switch_mode(match.group("ticker"), match.group("mode"))
            if kind == "watchlist":
                return show_watchlist()
            if kind == "positions":
                return show_positions()
            if kind == "balance":
                return show_balance()
            if kind == "analyze":
                return analyze(match.group("ticker"))
            if kind == "scan":
                return trigger_scan()
            if kind == "buy":
                return manual_buy(
                    ticker=match.group("ticker"),
                    side=match.group("side"),
                    contracts=int(match.group("n")),
                    price_cents=int(match.group("price")),
                )
            if kind == "sell":
                return manual_sell(
                    ticker=match.group("ticker"),
                    contracts=int(match.group("n")),
                    price_cents=int(match.group("price")),
                    side=match.group("side"),
                )
            if kind == "alert":
                direction = match.group("direction").lower()
                if direction in {"over"}:
                    direction = "above"
                elif direction in {"under"}:
                    direction = "below"
                return set_alert(
                    ticker=match.group("ticker"),
                    alert_type=direction,
                    threshold=int(match.group("price")),
                )
        except Exception as exc:
            return _err(f"command failed: {exc}")
    return (
        "didn't catch that. Try one of:\n"
        "  watchlist · positions · balance · scan\n"
        "  watch <TICKER> manual|auto\n"
        "  analyze <TICKER>\n"
        "  buy <N> <TICKER> yes|no at <P>\n"
        "  help"
    )


def _as_json(value: Any) -> str:
    """JSON-encode any return for CLI consumption."""
    if isinstance(value, str):
        return value
    return json.dumps(value, indent=2, default=str)


if __name__ == "__main__":
    import sys

    db.init_db()
    if len(sys.argv) < 2:
        print("usage: watchlist.py '<telegram command text>'")
        sys.exit(1)
    print(_as_json(handle_command(" ".join(sys.argv[1:]))))