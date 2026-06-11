"""Watchlist monitoring and trade-execution loop for signl.

The scanner is the cron-driven heart of the bot. Every tick it walks the
active watchlist, fetches a fresh price for each market, evaluates alerts,
and — depending on the market's mode — either places an auto-trade or
returns a manual-update report for the OpenClaw skill to forward to
Telegram.
"""

from __future__ import annotations

import os
import time
import traceback
from typing import Any

from dotenv import load_dotenv

import db
import kalshi_client as kc
import risk
import sentiment

load_dotenv()

DEFAULT_MAX_POSITION_PCT = float(os.environ.get("SIGNL_MAX_POSITION_PCT", "0.05"))
DEFAULT_MIN_EDGE = float(os.environ.get("SIGNL_MIN_EDGE", "0.05"))
DEFAULT_KELLY_FRACTION = float(os.environ.get("SIGNL_KELLY_FRACTION", "0.25"))
SCAN_THROTTLE_SECONDS = float(os.environ.get("SIGNL_SCAN_THROTTLE", "1.0"))


def _format_cents(value: int | float | None) -> str:
    """Format a cents value as ``"45¢"`` (or ``"n/a"`` if unknown)."""
    if value is None:
        return "n/a"
    try:
        return f"{int(value)}¢"
    except (TypeError, ValueError):
        return "n/a"


def check_market(ticker: str) -> dict[str, Any] | str:
    """Refresh price for ``ticker`` and update DB-tracked positions + alerts.

    Returns a snapshot dict (used by the higher-level scan loop) or, on
    failure, an ``"ERROR: ..."`` string suitable for Telegram.
    """
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return "ERROR: ticker is required"
    try:
        market = kc.get_market(ticker)
    except kc.KalshiAPIError as exc:
        return f"ERROR: could not fetch {ticker}: {exc}"

    db.update_last_checked(ticker)
    yes_price = (
        market.get("yes_ask")
        or market.get("last_price")
        or market.get("yes_bid")
    )
    fired: list[dict[str, Any]] = []
    if yes_price is not None:
        db.update_position_price(ticker, int(yes_price))
        evaluated = db.evaluate_alerts(ticker, int(yes_price))
        if isinstance(evaluated, list):
            fired = evaluated
    return {
        "ticker": ticker,
        "title": market.get("title"),
        "yes_bid": market.get("yes_bid"),
        "yes_ask": market.get("yes_ask"),
        "no_bid": market.get("no_bid"),
        "no_ask": market.get("no_ask"),
        "volume": market.get("volume"),
        "status": market.get("status"),
        "close_time": market.get("close_time"),
        "yes_price": yes_price,
        "alerts_fired": fired,
    }


def _balance_cents() -> int:
    """Best-effort fetch of the Kalshi cash balance, defaulting to 0 on error."""
    try:
        bal = kc.get_balance()
        return int(bal.get("balance_cents") or 0)
    except kc.KalshiAPIError:
        return 0
    except Exception:
        return 0


def run_auto_trade(ticker: str) -> str:
    """Run the full auto-trade pipeline for a single market.

    Steps: analyse via Nemotron → risk-check → size → place a limit order on
    Kalshi → log the trade. Returns a Telegram-friendly summary string.
    """
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return "ERROR: ticker is required"
    try:
        analysis = sentiment.get_full_analysis(ticker)
    except Exception as exc:
        return f"ERROR: analysis failed for {ticker}: {exc}"
    if "error" in analysis:
        return f"ERROR: analysis failed for {ticker}: {analysis['error']}"

    s = analysis.get("sentiment") or {}
    if "error" in s:
        return f"ERROR: sentiment failed for {ticker}: {s['error']}"

    probability = int(s.get("probability", 0))
    confidence = str(s.get("confidence", "low"))
    action = str(s.get("recommended_action", "hold"))
    reasoning = str(s.get("reasoning", ""))
    title = analysis.get("title") or ticker

    if action == "buy_yes":
        side = "yes"
        price = analysis.get("yes_ask") or analysis.get("yes_price_used")
        effective_prob = probability
    elif action == "buy_no":
        side = "no"
        no_price = analysis.get("no_ask")
        yes_for_sizing = analysis.get("yes_bid") or analysis.get("yes_price_used")
        price = no_price if no_price is not None else (
            100 - int(yes_for_sizing) if yes_for_sizing else None
        )
        effective_prob = 100 - probability
    else:
        return (
            f"[AUTO] {ticker} — HOLD\n"
            f"{title}\n"
            f"prob={probability}% conf={confidence} px={_format_cents(analysis.get('yes_ask'))}\n"
            f"{reasoning}"
        )

    if price is None:
        return f"ERROR: no usable price for {ticker} ({side} side)"
    try:
        price = int(price)
    except (TypeError, ValueError):
        return f"ERROR: bad price for {ticker}: {price!r}"
    if not 1 <= price <= 99:
        return f"ERROR: price out of range for {ticker}: {price}¢"

    if not risk.should_trade(effective_prob, price, min_edge=DEFAULT_MIN_EDGE):
        return (
            f"[AUTO] {ticker} — SKIP (edge too small)\n"
            f"{title}\n"
            f"prob={probability}% px={_format_cents(analysis.get('yes_ask'))} "
            f"side={side}@{price}¢ conf={confidence}\n"
            f"{reasoning}"
        )

    balance = _balance_cents()
    if balance <= 0:
        return (
            f"[AUTO] {ticker} — SKIP (no balance)\n"
            f"would have bought {side.upper()} @ {price}¢ ({title})"
        )
    try:
        contracts = risk.calculate_position_size(
            probability=effective_prob,
            yes_price_cents=price,
            balance_cents=balance,
            max_position_pct=DEFAULT_MAX_POSITION_PCT,
            kelly_fraction=DEFAULT_KELLY_FRACTION,
        )
    except ValueError as exc:
        return f"ERROR: position sizing failed for {ticker}: {exc}"
    if contracts <= 0:
        return (
            f"[AUTO] {ticker} — SKIP (sized to 0 contracts)\n"
            f"{title} side={side}@{price}¢ bal={balance}¢"
        )

    try:
        order = kc.place_order(
            ticker=ticker,
            side=side,
            action="buy",
            contracts=contracts,
            price_cents=price,
        )
    except kc.KalshiAPIError as exc:
        db.log_trade(
            ticker=ticker,
            action="buy",
            side=side,
            contracts=contracts,
            price=price,
            reason=f"auto: order rejected ({exc})",
            sentiment_score=float(probability),
            confidence=confidence,
        )
        return f"ERROR: order failed for {ticker}: {exc}"

    db.log_trade(
        ticker=ticker,
        action="buy",
        side=side,
        contracts=contracts,
        price=price,
        reason=f"auto: {reasoning[:200]}",
        sentiment_score=float(probability),
        confidence=confidence,
    )
    db.upsert_position(
        ticker=ticker,
        side=side,
        num_contracts=contracts,
        entry_price=price,
        current_price=price,
    )
    return (
        f"[AUTO ✅] {ticker} — BUY {contracts} {side.upper()} @ {price}¢\n"
        f"{title}\n"
        f"prob={probability}% conf={confidence} order_id={order.get('order_id')}\n"
        f"{reasoning}"
    )


def run_manual_update(ticker: str) -> str:
    """Build a manual-mode briefing for the user (does not trade)."""
    ticker = (ticker or "").strip().upper()
    if not ticker:
        return "ERROR: ticker is required"
    try:
        analysis = sentiment.get_full_analysis(ticker)
    except Exception as exc:
        return f"ERROR: analysis failed for {ticker}: {exc}"
    if "error" in analysis:
        return f"ERROR: analysis failed for {ticker}: {analysis['error']}"

    s = analysis.get("sentiment") or {}
    title = analysis.get("title") or ticker
    yes_ask = analysis.get("yes_ask")
    yes_bid = analysis.get("yes_bid")
    prob = s.get("probability")
    conf = s.get("confidence", "?")
    action = s.get("recommended_action", "hold")
    factors = s.get("key_factors") or []
    reasoning = s.get("reasoning", "")

    factor_lines = "\n".join(f"  • {f}" for f in factors) if factors else "  (none)"
    edge_str = "n/a"
    if prob is not None and yes_ask is not None:
        try:
            edge_pct = int(prob) - int(yes_ask)
            edge_str = f"{edge_pct:+d} pts"
        except (TypeError, ValueError):
            edge_str = "n/a"

    suggestion = {
        "buy_yes": "buy YES",
        "buy_no": "buy NO",
        "hold": "hold",
    }.get(action, "hold")

    return (
        f"[MANUAL] {ticker} — {title}\n"
        f"price: YES bid {_format_cents(yes_bid)} / ask {_format_cents(yes_ask)}  "
        f"vol {analysis.get('volume') or 0}\n"
        f"signl estimate: {prob if prob is not None else '?'}% (conf {conf})\n"
        f"edge vs market: {edge_str}\n"
        f"suggested: {suggestion}\n"
        f"factors:\n{factor_lines}\n"
        f"reasoning: {reasoning}\n"
        f"reply:  buy <n> {ticker} {('yes' if action != 'buy_no' else 'no')} at <price>"
    )


def scan_all() -> list[str]:
    """Walk the watchlist once and return one update message per market."""
    db.init_db()
    watch = db.get_watchlist()
    if isinstance(watch, str):
        return [watch]
    if not watch:
        return ["[SCAN] watchlist is empty"]

    messages: list[str] = []
    for entry in watch:
        ticker = entry["ticker"]
        mode = entry["mode"]
        try:
            snap = check_market(ticker)
            if isinstance(snap, str):
                messages.append(snap)
                continue
            for alert in snap.get("alerts_fired", []) or []:
                direction = (
                    "above"
                    if alert["alert_type"] == "price_above"
                    else "below"
                )
                messages.append(
                    f"[ALERT] {ticker} crossed {direction} "
                    f"{alert['threshold']}¢ (now {alert['current_price']}¢)"
                )
            if mode == "auto":
                messages.append(run_auto_trade(ticker))
            else:
                messages.append(run_manual_update(ticker))
        except Exception as exc:
            messages.append(
                f"ERROR: scan crashed on {ticker}: {exc}\n{traceback.format_exc(limit=2)}"
            )
        time.sleep(SCAN_THROTTLE_SECONDS)
    return messages


def format_watchlist() -> str:
    """Render the watchlist as a fixed-width table for Telegram."""
    db.init_db()
    watch = db.get_watchlist()
    if isinstance(watch, str):
        return watch
    if not watch:
        return "watchlist is empty. add a market with: add <TICKER> auto|manual"

    rows: list[tuple[str, str, str, str]] = []
    for entry in watch:
        ticker = entry["ticker"]
        mode = entry["mode"]
        price = "?"
        try:
            m = kc.get_market(ticker)
            yes_ask = m.get("yes_ask")
            yes_bid = m.get("yes_bid")
            if yes_ask is not None and yes_bid is not None:
                price = f"{yes_bid}¢/{yes_ask}¢"
            elif yes_ask is not None:
                price = f"{yes_ask}¢"
        except kc.KalshiAPIError:
            price = "err"
        pos = db.get_position(ticker)
        if isinstance(pos, dict):
            pos_str = f"{pos['num_contracts']} {pos['side'].upper()}@{pos['entry_price']}¢"
        else:
            pos_str = "-"
        rows.append((ticker, mode, price, pos_str))

    widths = [
        max(len("TICKER"), *(len(r[0]) for r in rows)),
        max(len("MODE"), *(len(r[1]) for r in rows)),
        max(len("PRICE"), *(len(r[2]) for r in rows)),
        max(len("POSITION"), *(len(r[3]) for r in rows)),
    ]
    header = (
        f"{'TICKER'.ljust(widths[0])}  "
        f"{'MODE'.ljust(widths[1])}  "
        f"{'PRICE'.ljust(widths[2])}  "
        f"{'POSITION'.ljust(widths[3])}"
    )
    lines = [header, "-" * len(header)]
    for r in rows:
        lines.append(
            f"{r[0].ljust(widths[0])}  "
            f"{r[1].ljust(widths[1])}  "
            f"{r[2].ljust(widths[2])}  "
            f"{r[3].ljust(widths[3])}"
        )
    return "\n".join(lines)


def push_to_telegram(text: str, parse_mode: str | None = None) -> str:
    """Send ``text`` to ``TELEGRAM_CHAT_ID`` via the bot API.

    Returns ``"ok"`` on success or an ``"ERROR: ..."`` string. Silently no-ops
    when ``TELEGRAM_BOT_TOKEN`` / ``TELEGRAM_CHAT_ID`` are not configured.
    Long messages are split on paragraph boundaries so we never exceed
    Telegram's 4096-character limit.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return "skipped: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set"
    if not text or not text.strip():
        return "skipped: empty message"
    import requests as _r

    def _send_chunk(chunk: str) -> str:
        payload: dict[str, Any] = {"chat_id": chat, "text": chunk}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        try:
            resp = _r.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                data=payload,
                timeout=20,
            )
        except _r.RequestException as exc:
            return f"ERROR: telegram request failed: {exc}"
        if not resp.ok:
            body = resp.text[:200] if resp.text else ""
            if parse_mode and "parse" in body.lower():
                payload.pop("parse_mode", None)
                try:
                    resp = _r.post(
                        f"https://api.telegram.org/bot{token}/sendMessage",
                        data=payload,
                        timeout=20,
                    )
                except _r.RequestException as exc:
                    return f"ERROR: telegram retry failed: {exc}"
                if resp.ok:
                    return "ok"
            return f"ERROR: telegram {resp.status_code}: {body}"
        return "ok"

    if len(text) <= 3800:
        return _send_chunk(text)
    paragraphs = text.split("\n\n")
    buf = ""
    last = "ok"
    for p in paragraphs:
        candidate = (buf + "\n\n" + p) if buf else p
        if len(candidate) > 3800:
            if buf:
                last = _send_chunk(buf)
            buf = p
        else:
            buf = candidate
    if buf:
        last = _send_chunk(buf)
    return last


def scan_and_push() -> dict[str, Any]:
    """Run :func:`scan_all` and push every per-market message to Telegram.

    Returns a small report dict used by the cron wrapper for logging.
    """
    messages = scan_all()
    pushed = 0
    failed: list[str] = []
    skipped = 0
    for msg in messages:
        if not msg or not msg.strip():
            continue
        result = push_to_telegram(msg)
        if result == "ok":
            pushed += 1
        elif result.startswith("skipped"):
            skipped += 1
        else:
            failed.append(result)
    return {
        "messages": len(messages),
        "pushed": pushed,
        "skipped": skipped,
        "failed": failed,
    }


if __name__ == "__main__":
    import sys

    db.init_db()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if cmd == "scan":
        for m in scan_all():
            print(m)
            print("---")
    elif cmd == "scan-and-push":
        import json as _json

        print(_json.dumps(scan_and_push(), indent=2, default=str))
    elif cmd == "watchlist":
        print(format_watchlist())
    elif cmd == "check" and len(sys.argv) > 2:
        print(check_market(sys.argv[2]))
    elif cmd == "auto" and len(sys.argv) > 2:
        print(run_auto_trade(sys.argv[2]))
    elif cmd == "manual" and len(sys.argv) > 2:
        print(run_manual_update(sys.argv[2]))
    elif cmd == "push" and len(sys.argv) > 2:
        print(push_to_telegram(" ".join(sys.argv[2:])))
    else:
        print(
            "usage: scanner.py "
            "[scan|scan-and-push|watchlist|check TICKER|auto TICKER|manual TICKER|push TEXT]"
        )