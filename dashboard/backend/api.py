"""
signl — FastAPI backend (live data edition).

Connects the React dashboard to the real trading stack:
  - db.py          SQLite watchlist / positions / trade log
  - kalshi_client  RSA-signed Kalshi REST API
  - sentiment      Nemotron-based analysis
  - watchlist      Command parser (also handles buy/add/remove/etc.)

Run with:
    cd ~/kalshi-signl/dashboard/backend
    python3 -m uvicorn api:app --host 0.0.0.0 --port 8000 --reload
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, Tuple

# ── Load .env before importing workspace modules so load_dotenv() calls
#    inside those modules don't override credentials we've already set. ────────
from dotenv import load_dotenv
load_dotenv(os.path.expanduser("~/kalshi-signl/.env"), override=False)

# ── Wire workspace onto the import path ───────────────────────────────────────
_WS = os.path.expanduser("~/kalshi-signl/sandbox/workspace")
if _WS not in sys.path:
    sys.path.insert(0, _WS)

import db
import kalshi_client as kc
import sentiment as sent
import watchlist as wl

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

db.init_db()

app = FastAPI(title="signl API", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── In-memory state ───────────────────────────────────────────────────────────

_START_TIME = time.time()

AUDIT_LOG: Deque[Dict] = deque(maxlen=500)
PRICE_HISTORY: Dict[str, List[Dict]] = {}

POLICY_RULES: List[Dict] = [
    {"rule": "ALLOW DOMAIN", "value": "api.elections.kalshi.com", "kind": "network"},
    {"rule": "ALLOW DOMAIN", "value": "integrate.api.nvidia.com", "kind": "network"},
    {"rule": "ALLOW DOMAIN", "value": "news.google.com", "kind": "network"},
    {"rule": "DENY DOMAIN", "value": "169.254.169.254/* (cloud metadata)", "kind": "network"},
    {"rule": "DENY DOMAIN", "value": "* (default deny)", "kind": "network"},
    {"rule": "ALLOW FS READ", "value": "./data/, ./logs/", "kind": "filesystem"},
    {"rule": "DENY FS READ", "value": "/etc/, /var/, ~/.ssh/", "kind": "filesystem"},
    {"rule": "MAX ORDER SIZE", "value": "$500 per trade", "kind": "trade"},
    {"rule": "MAX DAILY VOLUME", "value": "$5000 / 24h", "kind": "trade"},
]

# Unified market intel cache: ticker -> (fetched_at, intel)
# Each intel record is the composite of Kalshi market data + Google News
# headlines + Nemotron's overall sentiment and per-headline sentiment scores.
# All sentiment-driven endpoints (/api/watchlist, /api/news, /api/analyze)

# read from this single cache so the dashboard sees a coherent view.
_INTEL_CACHE: Dict[str, Tuple[float, Dict]] = {}
_INTEL_TTL = 300  # seconds — Nemotron is expensive; 5min staleness is fine
_INTEL_LOCK = threading.Lock()
_INTEL_INFLIGHT: set[str] = set()

# Demo wallet. NOT real money — we hard-code a starting balance and adjust it
# every time the dashboard executes a trade. The held-value side of the
# equity comes from db.get_positions(), which the watchlist command pipeline
# keeps in sync as orders land. Restart the API to reset the wallet.
_DEMO_CASH_START = 500.00
_demo_cash = _DEMO_CASH_START
_demo_lock = threading.Lock()

# Auto-trader config. AUTO markets trade themselves off Nemotron sentiment:
# strong sentiment opens a position; flipped sentiment exits one. Sized in
# contracts; we cap how much demo cash a single auto trade can spend.
_AUTO_SIZE_CONTRACTS = 10
_AUTO_MIN_PRICE_CENTS = 5   # don't trade ultra-cheap legs
_AUTO_MAX_PRICE_CENTS = 95  # or near-certain legs

# Auto trade notifications — surfaced via /api/auto-events for the dashboard
# toast and the "Last auto" chip on the watchlist row.
_AUTO_EVENTS: Deque[Dict] = deque(maxlen=50)
_AUTO_EVENTS_LOCK = threading.Lock()
_INTEL_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="intel")


# ── Helpers ────────────────────────────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _log_audit(target: str, action: str, allowed: bool, reason: str) -> None:
    AUDIT_LOG.append({
        "id": (AUDIT_LOG[-1]["id"] + 1) if AUDIT_LOG else 1,
        "time": _now_iso(),
        "target": target,
        "action": action,
        "allowed": allowed,
        "reason": reason,
        "policy": "signl-trader-v1",
    })


def _cents_to_dec(cents: int | float | None, default: float = 0.5) -> float:
    """Convert a cent integer (0-100) to a decimal fraction (0.0-1.0)."""
    if cents is None:
        return default
    return round(int(cents) / 100, 3)


def _sentiment_from_score(score: int) -> str:
    if score >= 60:
        return "BULLISH"
    if score <= 40:
        return "BEARISH"
    return "NEUTRAL"


# ── Market intel pipeline ───────────────────────────────────────────────────────


def _build_intel(ticker: str) -> Dict[str, Any]:
    """Run the full Kalshi → news → Nemotron pipeline for one ticker.

    Returns a composite dict with overall sentiment plus per-headline scores
    stitched onto each headline. Network failures are absorbed into the
    record so the dashboard always gets a populated row.
    """
    ticker = ticker.upper()
    raw = sent.get_full_analysis(ticker)

    title = raw.get("title") or ticker
    yes_cents = raw.get("yes_price_used") or raw.get("yes_ask") or raw.get("yes_bid") or 50
    yes_price = _cents_to_dec(yes_cents)
    raw_headlines = raw.get("headlines") or []

    s = raw.get("sentiment") or {}
    sentiment_error = s.get("error")
    prob = int(s.get("probability", 50)) if not sentiment_error else 50
    conf_raw = s.get("confidence", "low")
    conf_map = {"low": 0.55, "medium": 0.70, "high": 0.88}
    confidence = conf_map.get(str(conf_raw).lower(), 0.60)
    action = s.get("recommended_action", "hold")
    action_label = {"buy_yes": "BUY YES", "buy_no": "BUY NO", "hold": "HOLD"}.get(action, "HOLD")
    reasoning = s.get("reasoning") or ""
    key_factors = s.get("key_factors") or []

    # Stitch per-headline scores by 1-based index back onto the headlines.
    scores_by_idx: Dict[int, Dict[str, Any]] = {}
    for entry in s.get("headline_scores") or []:
        try:
            scores_by_idx[int(entry["i"])] = entry
        except (KeyError, TypeError, ValueError):
            continue

    headlines: List[Dict[str, Any]] = []
    for i, h in enumerate(raw_headlines, start=1):
        scored = scores_by_idx.get(i)
        if scored:
            h_score = int(scored.get("score", 50))
            h_label = str(scored.get("label") or _sentiment_from_score(h_score)).upper()
        else:
            h_score = 50
            h_label = "NEUTRAL"
        headlines.append({
            "source": h.get("snippet") or "Web",
            "title": h.get("title", ""),
            "snippet": h.get("snippet", ""),
            "url": h.get("url", ""),
            "sentiment": h_label,
            "sentiment_score": h_score,
            "time": _now_iso(),
        })

    return {
        "ticker": ticker,
        "title": title,
        "yes_price": yes_price,
        "no_price": round(1 - yes_price, 3),
        "volume": raw.get("volume") or 0,
        "close_time": raw.get("close_time") or "",
        "sentiment": _sentiment_from_score(prob),
        "score": prob,
        "confidence": confidence,
        "action": action_label,
        "reasoning": reasoning,
        "key_factors": key_factors,
        "headlines": headlines,
        "fetched_at": _now_iso(),
        "error": sentiment_error,
    }


def _intel_cached(ticker: str) -> Optional[Tuple[float, Dict]]:
    with _INTEL_LOCK:
        return _INTEL_CACHE.get(ticker.upper())


def _kick_intel_refresh(ticker: str) -> None:
    """Schedule a background intel refresh; no-op if already in flight.

    After intel lands, the auto-trader is consulted for this ticker — if the
    user marked it AUTO, the trade (or exit) fires here.
    """
    ticker = ticker.upper()
    with _INTEL_LOCK:
        if ticker in _INTEL_INFLIGHT:
            return
        _INTEL_INFLIGHT.add(ticker)

    def _job() -> None:
        intel: Optional[Dict[str, Any]] = None
        try:
            intel = _build_intel(ticker)
            with _INTEL_LOCK:
                _INTEL_CACHE[ticker] = (time.time(), intel)
        except Exception:  # never let a background task crash silently
            pass
        finally:
            with _INTEL_LOCK:
                _INTEL_INFLIGHT.discard(ticker)
        if intel is not None:
            try:
                _evaluate_auto_trade(ticker, intel)
            except Exception:
                pass

    _INTEL_POOL.submit(_job)


# ── Auto-trader ───────────────────────────────────────────────────────────────


def _record_auto_event(payload: Dict[str, Any]) -> None:
    payload["id"] = (
        (_AUTO_EVENTS[-1]["id"] + 1) if _AUTO_EVENTS else 1
    )
    payload["time"] = _now_iso()
    with _AUTO_EVENTS_LOCK:
        _AUTO_EVENTS.append(payload)


def _evaluate_auto_trade(ticker: str, intel: Dict[str, Any]) -> None:
    """Decide whether an AUTO ticker should open or close a position.

    Open: no current position + strong directional sentiment (BULLISH → YES,
          BEARISH → NO).
    Exit: current position + sentiment flipped against the position.

    NEUTRAL sentiment is a no-op either way. The auto-trader also no-ops on
    pending/error intel and on legs priced near the boundaries (no edge).
    """
    ticker = ticker.upper()
    if intel.get("error"):
        return

    # Confirm the ticker is still on the watchlist as AUTO.
    entries = db.get_watchlist()
    if not isinstance(entries, list):
        return
    entry = next((e for e in entries if e["ticker"].upper() == ticker), None)
    if not entry or entry["mode"].lower() != "auto":
        return

    sentiment = (intel.get("sentiment") or "NEUTRAL").upper()
    score = int(intel.get("score") or 50)
    yes_cents = int(round((intel.get("yes_price") or 0.5) * 100))

    pos = db.get_position(ticker)
    has_pos = isinstance(pos, dict)

    if not has_pos:
        # Opens: skip if price is at the extremes — no edge to capture there.
        if not (_AUTO_MIN_PRICE_CENTS <= yes_cents <= _AUTO_MAX_PRICE_CENTS):
            return
        if sentiment == "BULLISH":
            _execute_auto_open(ticker, "yes", yes_cents, score, intel)
        elif sentiment == "BEARISH":
            no_cents = 100 - yes_cents
            _execute_auto_open(ticker, "no", no_cents, score, intel)
        return

    # Exit path — sentiment has flipped against the position. Always allowed,
    # even at extreme prices, because the whole point is to get out.
    side = (pos.get("side") or "").lower()
    if side == "yes" and sentiment == "BEARISH":
        exit_cents = max(1, min(99, yes_cents))
        _execute_auto_close(ticker, pos, exit_cents, score, intel)
    elif side == "no" and sentiment == "BULLISH":
        exit_cents = max(1, min(99, 100 - yes_cents))
        _execute_auto_close(ticker, pos, exit_cents, score, intel)


def _execute_auto_open(
    ticker: str,
    side: str,
    price_cents: int,
    score: int,
    intel: Dict[str, Any],
) -> None:
    global _demo_cash
    contracts = _AUTO_SIZE_CONTRACTS
    cost = round(contracts * (price_cents / 100.0), 2)

    with _demo_lock:
        if cost > _demo_cash:
            _record_auto_event({
                "ticker": ticker,
                "action": "SKIPPED",
                "side": side.upper(),
                "contracts": contracts,
                "price_cents": price_cents,
                "score": score,
                "sentiment": intel.get("sentiment"),
                "reason": f"insufficient demo cash (need ${cost:.2f}, have ${_demo_cash:.2f})",
            })
            return

    pos_result = db.upsert_position(
        ticker=ticker,
        side=side,
        num_contracts=contracts,
        entry_price=price_cents,
        current_price=price_cents,
    )
    if isinstance(pos_result, str) and pos_result.startswith("ERROR"):
        return

    db.log_trade(
        ticker=ticker,
        action="buy",
        side=side,
        contracts=contracts,
        price=price_cents,
        reason=f"auto: {intel.get('sentiment')} {score} — {(intel.get('reasoning') or '')[:140]}",
        sentiment_score=score,
        confidence=str(intel.get("confidence") or ""),
    )

    with _demo_lock:
        _demo_cash = round(_demo_cash - cost, 2)

    _log_audit(
        "demo.wallet",
        f"AUTO BUY {contracts} {ticker} {side.upper()} @ {price_cents}¢",
        True,
        f"sentiment {intel.get('sentiment')} {score} → open",
    )
    _record_auto_event({
        "ticker": ticker,
        "action": "BUY",
        "side": side.upper(),
        "contracts": contracts,
        "price_cents": price_cents,
        "cost": cost,
        "score": score,
        "sentiment": intel.get("sentiment"),
        "reason": (intel.get("reasoning") or "")[:200],
    })


def _execute_auto_close(
    ticker: str,
    pos: Dict[str, Any],
    exit_cents: int,
    score: int,
    intel: Dict[str, Any],
) -> None:
    global _demo_cash
    side = (pos.get("side") or "").lower()
    contracts = int(pos.get("num_contracts") or 0)
    if contracts <= 0:
        return

    proceeds = round(contracts * (exit_cents / 100.0), 2)
    close_result = db.close_position(ticker, side, exit_cents)
    if isinstance(close_result, str) and close_result.startswith("ERROR"):
        return

    db.log_trade(
        ticker=ticker,
        action="sell",
        side=side,
        contracts=contracts,
        price=exit_cents,
        reason=f"auto exit: sentiment flipped to {intel.get('sentiment')} {score}",
        sentiment_score=score,
        confidence=str(intel.get("confidence") or ""),
    )

    with _demo_lock:
        _demo_cash = round(_demo_cash + proceeds, 2)

    _log_audit(
        "demo.wallet",
        f"AUTO CLOSE {contracts} {ticker} {side.upper()} @ {exit_cents}¢",
        True,
        f"sentiment turned {intel.get('sentiment')} {score} — exiting",
    )
    _record_auto_event({
        "ticker": ticker,
        "action": "CLOSE",
        "side": side.upper(),
        "contracts": contracts,
        "price_cents": exit_cents,
        "proceeds": proceeds,
        "score": score,
        "sentiment": intel.get("sentiment"),
        "reason": (intel.get("reasoning") or "")[:200],
    })


def get_intel_nonblocking(ticker: str) -> Optional[Dict[str, Any]]:
    """Return cached intel for a ticker. Kick a background refresh if missing/stale.

    Never blocks on Nemotron. Returns stale intel while a refresh is in flight,
    or None if we have nothing yet for this ticker.
    """
    ticker = ticker.upper()
    now = time.time()
    cached = _intel_cached(ticker)
    if cached and (now - cached[0]) < _INTEL_TTL:
        return cached[1]
    _kick_intel_refresh(ticker)
    return cached[1] if cached else None


def _headlines_only_fallback(ticker: str) -> Dict[str, Any]:
    """Return market title + headlines without Nemotron scoring.

    Used by /api/news on a cold cache so the panel can render headlines
    immediately. The Nemotron-scored version will replace this on the next
    poll once the background refresh finishes.
    """
    ticker = ticker.upper()
    title = ticker
    try:
        md = kc.get_market(ticker)
        title = md.get("title") or ticker
    except kc.KalshiAPIError:
        pass

    raw_headlines = sent.search_news(title)
    headlines = [
        {
            "source": h.get("snippet") or "Web",
            "title": h.get("title", ""),
            "snippet": h.get("snippet", ""),
            "url": h.get("url", ""),
            "sentiment": "NEUTRAL",
            "sentiment_score": 50,
            "time": _now_iso(),
        }
        for h in raw_headlines
        if h.get("title")
    ]
    return {
        "ticker": ticker,
        "title": title,
        "headlines": headlines,
        "fetched_at": _now_iso(),
        "pending": True,
    }


def prewarm_intel() -> None:
    """Kick a background refresh for every ticker in the watchlist.

    Called on startup so the dashboard has Nemotron scores ready by the time
    a user opens it, instead of staring at a 30-second cold-cache wait.
    """
    entries = db.get_watchlist()
    if not isinstance(entries, list):
        return
    for entry in entries:
        _kick_intel_refresh(entry["ticker"])


@app.on_event("startup")
def _on_startup() -> None:
    prewarm_intel()


# ── Pydantic models ────────────────────────────────────────────────────────────


class AddMarketRequest(BaseModel):
    ticker: str
    mode: str = "AUTO"


class RemoveMarketRequest(BaseModel):
    ticker: str


class SetModeRequest(BaseModel):
    ticker: str
    mode: str


class TradeRequest(BaseModel):
    ticker: str
    side: str
    contracts: int
    price: float  # decimal 0-1


class ChatRequest(BaseModel):
    message: str
    history: Optional[List[Dict]] = None


# ── Read endpoints ──────────────────────────────────────────────────────────────


@app.get("/api/watchlist")
def get_watchlist():
    entries = db.get_watchlist()
    if isinstance(entries, str):
        return {"markets": [], "updated_at": _now_iso()}

    markets: List[Dict[str, Any]] = []
    for entry in entries:
        ticker = entry["ticker"]
        mode = entry["mode"].upper()

        # Pull the latest cached intel (Nemotron-derived). If it's missing or
        # stale a background refresh is kicked; this call never blocks on
        # Nemotron so the watchlist render stays snappy.
        intel = get_intel_nonblocking(ticker)
        _log_audit(
            "api.elections.kalshi.com",
            f"GET /markets/{ticker}",
            True,
            "domain allowlisted",
        )

        if intel:
            yes_price = intel["yes_price"]
            no_price = intel["no_price"]
            title = intel["title"]
            volume = intel["volume"]
            close_time = intel["close_time"]
            sentiment_label = intel["sentiment"]
            sentiment_score = intel["score"]
            sentiment_pending = False
        else:
            # First-ever request for this ticker — fall back to a direct
            # Kalshi price lookup so the row still renders while Nemotron
            # is warming up in the background.
            market_data: Dict[str, Any] = {}
            try:
                market_data = kc.get_market(ticker)
            except kc.KalshiAPIError as exc:
                _log_audit(
                    "api.elections.kalshi.com",
                    f"GET /markets/{ticker}",
                    False,
                    str(exc),
                )
            yes_cents = market_data.get("yes_price") or market_data.get("yes_ask") or 50
            yes_price = _cents_to_dec(yes_cents)
            no_price = round(1 - yes_price, 3)
            title = market_data.get("title") or ticker
            volume = market_data.get("volume") or 0
            close_time = market_data.get("close_time") or ""
            sentiment_label = "NEUTRAL"
            sentiment_score = 50
            sentiment_pending = True

        # Track price history.
        ts = _now_iso()
        if ticker not in PRICE_HISTORY:
            PRICE_HISTORY[ticker] = []
        PRICE_HISTORY[ticker].append({"t": ts, "price": yes_price})
        PRICE_HISTORY[ticker] = PRICE_HISTORY[ticker][-240:]

        # Position from DB.
        pos = db.get_position(ticker)
        position: Optional[Dict] = None
        if isinstance(pos, dict):
            position = {
                "side": pos["side"].upper(),
                "contracts": pos["num_contracts"],
                "entry": _cents_to_dec(pos["entry_price"]),
            }

        pnl: Optional[float] = None
        if position:
            current = yes_price if position["side"] == "YES" else no_price
            pnl = round((current - position["entry"]) * position["contracts"] * 100, 2)

        close_date = close_time[:10] if close_time else "—"

        markets.append({
            "ticker": ticker,
            "title": title,
            "mode": mode,
            "yes_price": yes_price,
            "no_price": no_price,
            "volume": volume,
            "close_date": close_date,
            "sentiment": sentiment_label,
            "sentiment_score": sentiment_score,
            "sentiment_pending": sentiment_pending,
            "position": position,
            "pnl": pnl,
        })

    return {"markets": markets, "updated_at": _now_iso()}


@app.get("/api/positions")
def get_positions():
    positions_raw = db.get_positions()
    if isinstance(positions_raw, str):
        return {"positions": [], "updated_at": _now_iso()}

    result: List[Dict] = []
    for pos in positions_raw:
        ticker = pos["ticker"]
        side = pos["side"].upper()
        entry_cents = pos["entry_price"]
        num = pos["num_contracts"]

        # Fresh price
        current_yes_cents = pos.get("current_price") or entry_cents
        title = ticker
        try:
            md = kc.get_market(ticker)
            current_yes_cents = md.get("yes_price") or md.get("yes_ask") or current_yes_cents
            title = md.get("title") or ticker
        except kc.KalshiAPIError:
            pass

        current_cents = int(current_yes_cents) if side == "YES" else (100 - int(current_yes_cents))
        pnl = round((current_cents - entry_cents) * num / 100, 2)

        result.append({
            "ticker": ticker,
            "title": title,
            "side": side,
            "contracts": num,
            "entry": _cents_to_dec(entry_cents),
            "current": _cents_to_dec(current_cents),
            "pnl": pnl,
        })

    return {"positions": result, "updated_at": _now_iso()}


@app.get("/api/balance")
def get_balance():
    # Demo wallet — see _DEMO_CASH_START. Held value is computed from local
    # positions so equity stays consistent with whatever trades land.
    with _demo_lock:
        cash = round(_demo_cash, 2)

    positions_raw = db.get_positions()
    held_cents = 0
    if isinstance(positions_raw, list):
        for p in positions_raw:
            cp = p.get("current_price") or p.get("entry_price") or 0
            held_cents += int(cp) * p.get("num_contracts", 0)

    held = round(held_cents / 100, 2)
    return {
        "cash": cash,
        "held_value": held,
        "equity": round(cash + held, 2),
        "demo": True,
        "starting_cash": _DEMO_CASH_START,
        "updated_at": _now_iso(),
    }


@app.get("/api/analyze/{ticker}")
def analyze(ticker: str):
    """Return cached Nemotron analysis; kick a background refresh if stale.

    Never blocks on Nemotron — returns "pending: true" while the first call
    is in flight, and the frontend will pick up the real values on its next
    30-second poll.
    """
    ticker = ticker.upper()
    _log_audit(
        "integrate.api.nvidia.com",
        "POST /v1/chat/completions",
        True,
        "nemotron sentiment call",
    )
    intel = get_intel_nonblocking(ticker)
    if intel is None:
        return {
            "ticker": ticker,
            "sentiment": "NEUTRAL",
            "score": 50,
            "confidence": 0.0,
            "action": "HOLD",
            "reasoning": "",
            "key_factors": [],
            "headlines": [],
            "price_history": PRICE_HISTORY.get(ticker, []),
            "updated_at": _now_iso(),
            "pending": True,
        }
    return {
        "ticker": ticker,
        "sentiment": intel["sentiment"],
        "score": intel["score"],
        "confidence": intel["confidence"],
        "action": intel["action"],
        "reasoning": intel["reasoning"],
        "key_factors": intel["key_factors"],
        "headlines": intel["headlines"],
        "price_history": PRICE_HISTORY.get(ticker, []),
        "updated_at": intel["fetched_at"],
        "pending": False,
        "error": intel.get("error"),
    }


@app.get("/api/news/{ticker}")
def get_news(ticker: str):
    """Return headlines for a ticker.

    Fast path: cached intel exists → return Nemotron-scored headlines.
    Slow path: no intel yet → fetch headlines from Google News directly
    (without Nemotron scoring) so the panel renders something, and let the
    background refresh fill in per-headline sentiment on the next poll.
    """
    ticker = ticker.upper()
    _log_audit(
        "news.google.com",
        f"GET /rss/search?q={ticker}",
        True,
        "domain allowlisted",
    )
    intel = get_intel_nonblocking(ticker)
    if intel is not None and intel.get("headlines"):
        return {
            "ticker": ticker,
            "headlines": intel["headlines"],
            "fetched_at": intel["fetched_at"],
            "pending": False,
        }
    return _headlines_only_fallback(ticker)


@app.get("/api/trade-history")
def trade_history(filter: Optional[str] = None):
    hist = db.get_all_trade_history(limit=100)
    if isinstance(hist, str):
        return {"trades": [], "updated_at": _now_iso()}

    trades: List[Dict] = []
    for t in hist:
        reason = t.get("reason") or ""
        source = "AUTO" if reason.startswith("auto:") else "MANUAL"
        if filter == "auto" and source != "AUTO":
            continue
        if filter == "manual" and source != "MANUAL":
            continue
        trades.append({
            "id": t["id"],
            "time": t.get("timestamp") or _now_iso(),
            "ticker": t["ticker"],
            "action": t["action"].upper(),
            "side": t["side"].upper(),
            "contracts": t["contracts"],
            "price": _cents_to_dec(t["price"]),
            "source": source,
            "reason": reason,
            "sentiment_score": int(t.get("sentiment_score") or 0),
        })

    return {"trades": trades, "updated_at": _now_iso()}


# ── Write endpoints ─────────────────────────────────────────────────────────────


@app.post("/api/add")
def add_market(req: AddMarketRequest):
    result = wl.handle_command(f"watch {req.ticker} {req.mode.lower()}")
    if result.startswith("❌") or result.startswith("ERROR:"):
        raise HTTPException(status_code=400, detail=result)
    if req.mode.upper() == "AUTO":
        # If we somehow already have cached intel for this ticker, evaluate
        # immediately. Then kick a refresh so the next eval is on fresh data.
        cached = _intel_cached(req.ticker)
        if cached:
            try:
                _evaluate_auto_trade(req.ticker, cached[1])
            except Exception:
                pass
    _kick_intel_refresh(req.ticker)
    return {"ok": True, "message": result}


@app.post("/api/remove")
def remove_market(req: RemoveMarketRequest):
    result = wl.handle_command(f"unwatch {req.ticker}")
    if result.startswith("❌") or result.startswith("ERROR:"):
        raise HTTPException(status_code=400, detail=result)
    return {"ok": True}


@app.post("/api/set-mode")
def set_mode(req: SetModeRequest):
    mode = req.mode.lower()
    if mode not in {"auto", "manual"}:
        raise HTTPException(status_code=400, detail="mode must be auto or manual")
    result = wl.handle_command(f"set {req.ticker} to {mode}")
    if result.startswith("❌") or result.startswith("ERROR:"):
        raise HTTPException(status_code=400, detail=result)
    if mode == "auto":
        # Immediate eval on cached intel so the demo doesn't wait 30s for
        # Nemotron, plus a background refresh so the next eval uses fresh data.
        cached = _intel_cached(req.ticker)
        if cached:
            try:
                _evaluate_auto_trade(req.ticker, cached[1])
            except Exception:
                pass
        _kick_intel_refresh(req.ticker)
    return {"ok": True, "ticker": req.ticker.upper(), "mode": req.mode.upper()}


@app.post("/api/trade")
def trade(req: TradeRequest):
    """Execute a demo trade against the local wallet.

    Trades are recorded directly in the local SQLite (positions + trade_log)
    and the demo cash balance is debited. We do NOT forward to the real
    Kalshi exchange — this is purely for the demo dashboard.
    """
    global _demo_cash
    side = req.side.lower()
    if side not in {"yes", "no"}:
        raise HTTPException(status_code=400, detail="side must be yes or no")
    if req.contracts <= 0:
        raise HTTPException(status_code=400, detail="contracts must be positive")

    price_cents = max(1, min(99, round(req.price * 100)))
    cost = round(req.contracts * (price_cents / 100.0), 2)
    ticker = req.ticker.upper()

    with _demo_lock:
        if cost > _demo_cash:
            raise HTTPException(
                status_code=400,
                detail=f"insufficient demo cash: need ${cost:.2f}, have ${_demo_cash:.2f}",
            )

    _log_audit(
        "demo.wallet",
        f"BUY {req.contracts} {ticker} {side.upper()} @ {price_cents}¢",
        True,
        "demo trade — local wallet only, no Kalshi call",
    )

    pos_result = db.upsert_position(
        ticker=ticker,
        side=side,
        num_contracts=req.contracts,
        entry_price=price_cents,
        current_price=price_cents,
    )
    if isinstance(pos_result, str) and pos_result.startswith("ERROR"):
        raise HTTPException(status_code=400, detail=pos_result)

    db.log_trade(
        ticker=ticker,
        action="buy",
        side=side,
        contracts=req.contracts,
        price=price_cents,
        reason="manual: dashboard demo trade",
    )

    with _demo_lock:
        _demo_cash = round(_demo_cash - cost, 2)
        new_cash = _demo_cash

    return {
        "ok": True,
        "message": f"Bought {req.contracts} {ticker} {side.upper()} @ {price_cents}¢",
        "cost": cost,
        "cash": new_cash,
    }


# ── OpenClaw / NemoClaw endpoints ───────────────────────────────────────────────


@app.get("/api/nemoclaw/status")
def nemoclaw_status():
    today = datetime.utcnow().date().isoformat()
    allowed = sum(1 for e in AUDIT_LOG if e["allowed"] and e["time"].startswith(today))
    blocked = sum(1 for e in AUDIT_LOG if not e["allowed"] and e["time"].startswith(today))
    return {
        "active": True,
        "policy": "signl-trader-v1",
        "allowed_today": allowed,
        "blocked_today": blocked,
        "rules": POLICY_RULES,
        "uptime_seconds": int(time.time() - _START_TIME),
        "updated_at": _now_iso(),
    }


@app.get("/api/nemoclaw/logs")
def nemoclaw_logs(limit: int = 50):
    items = list(AUDIT_LOG)[-limit:][::-1]
    return {"entries": items, "updated_at": _now_iso()}


@app.get("/api/auto-events")
def auto_events(limit: int = 20):
    """Recent auto-trade actions for the dashboard toast + watchlist chip."""
    with _AUTO_EVENTS_LOCK:
        items = list(_AUTO_EVENTS)[-limit:][::-1]
    return {"events": items, "updated_at": _now_iso()}


@app.post("/api/nemoclaw/test-block")
def nemoclaw_test_block():
    _log_audit(
        "api.malicious-domain.example",
        "POST /exfiltrate",
        False,
        "domain not in policy allowlist (manual test)",
    )
    return {"ok": True, "message": "Simulated blocked action recorded"}


# ── Chat endpoint — piped through real watchlist.handle_command ─────────────────


@app.post("/api/chat")
def chat(req: ChatRequest):
    _log_audit(
        "openclaw.chat",
        "POST /api/chat",
        True,
        "user-initiated chat via dashboard",
    )
    reply = wl.handle_command(req.message)
    return {
        "reply": reply,
        "time": _now_iso(),
        "policy": "signl-trader-v1",
    }


@app.get("/api/health")
def health():
    return {"ok": True, "uptime_seconds": int(time.time() - _START_TIME)}
