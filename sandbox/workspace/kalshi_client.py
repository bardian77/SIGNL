"""Kalshi REST API wrapper for the signl trading bot.

Uses Kalshi's RSA-PSS-SHA256 request-signing scheme. Every request includes:

    KALSHI-ACCESS-KEY:       the user's API key id
    KALSHI-ACCESS-TIMESTAMP: current UTC time in milliseconds (string)
    KALSHI-ACCESS-SIGNATURE: base64(RSA-PSS-SHA256(timestamp || METHOD || path))

The private key is loaded once and cached. ``path`` in the signed message is
the full URL path including the API version prefix (``/trade-api/v2/...``).

The base URL defaults to the demo environment (``demo-api.kalshi.co``) and
can be flipped to production by setting ``KALSHI_BASE_URL`` to
``https://api.elections.kalshi.com/trade-api/v2`` or the equivalent
``trading.kalshi.com`` endpoint.

Errors surface as :class:`KalshiAPIError`. Callers in this codebase translate
them into Telegram-friendly strings instead of letting them propagate.
"""

from __future__ import annotations

import base64
import os
import time
from typing import Any
from urllib.parse import urlparse

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from dotenv import load_dotenv

load_dotenv()

DEFAULT_BASE_URL = "https://demo-api.kalshi.co/trade-api/v2"
BASE_URL = os.environ.get("KALSHI_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
BASE_PATH = urlparse(BASE_URL).path.rstrip("/")  # e.g. "/trade-api/v2"
DEFAULT_TIMEOUT = float(os.environ.get("KALSHI_HTTP_TIMEOUT", "20"))
MAX_RETRIES = int(os.environ.get("KALSHI_MAX_RETRIES", "3"))

_private_key: RSAPrivateKey | None = None
_key_id: str | None = None


class KalshiAPIError(Exception):
    """Raised when the Kalshi API returns an error or fails after retries."""


def _load_key() -> tuple[str, RSAPrivateKey]:
    """Load and cache the RSA private key + ``KALSHI_KEY_ID``.

    Looks for the PEM in this order:
      1. file at ``KALSHI_PRIVATE_KEY_PATH``
      2. inline PEM in ``KALSHI_PRIVATE_KEY_PEM``
    """
    global _private_key, _key_id
    if _private_key is not None and _key_id is not None:
        return _key_id, _private_key

    key_id = (os.environ.get("KALSHI_KEY_ID") or "").strip()
    if not key_id:
        raise KalshiAPIError(
            "KALSHI_KEY_ID is not set; cannot sign Kalshi requests"
        )

    pem_path = (os.environ.get("KALSHI_PRIVATE_KEY_PATH") or "").strip()
    pem_inline = os.environ.get("KALSHI_PRIVATE_KEY_PEM")
    passphrase = os.environ.get("KALSHI_PRIVATE_KEY_PASSPHRASE")
    passphrase_bytes = passphrase.encode("utf-8") if passphrase else None

    if pem_path:
        expanded = os.path.expanduser(pem_path)
        try:
            with open(expanded, "rb") as fh:
                pem_bytes = fh.read()
        except OSError as exc:
            raise KalshiAPIError(
                f"could not read private key at {expanded}: {exc}"
            ) from exc
    elif pem_inline:
        pem_bytes = pem_inline.encode("utf-8")
    else:
        raise KalshiAPIError(
            "set KALSHI_PRIVATE_KEY_PATH (path to PEM) or KALSHI_PRIVATE_KEY_PEM "
            "(inline PEM content)"
        )

    try:
        key = serialization.load_pem_private_key(
            pem_bytes, password=passphrase_bytes
        )
    except Exception as exc:
        raise KalshiAPIError(f"could not parse RSA private key: {exc}") from exc
    if not isinstance(key, RSAPrivateKey):
        raise KalshiAPIError("private key is not RSA")

    _private_key = key
    _key_id = key_id
    return key_id, key


def _sign(method: str, path: str) -> tuple[str, str, str]:
    """Compute ``(key_id, timestamp_ms, signature_b64)`` for one request.

    ``path`` must be the full URL path including the API prefix
    (e.g. ``/trade-api/v2/markets/FOO``).
    """
    key_id, key = _load_key()
    timestamp_ms = str(int(time.time() * 1000))
    message = (timestamp_ms + method.upper() + path).encode("utf-8")
    try:
        # Kalshi spec: PSS with MGF1(SHA-256) and salt_length = SHA-256 digest size (32).
        # Using the integer 32 instead of the newer ``padding.PSS.DIGEST_LENGTH``
        # constant keeps this portable to older ``cryptography`` releases.
        signature = key.sign(
            message,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=32,
            ),
            hashes.SHA256(),
        )
    except Exception as exc:
        raise KalshiAPIError(f"failed to sign Kalshi request: {exc}") from exc
    return key_id, timestamp_ms, base64.b64encode(signature).decode("ascii")


def _request(
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send a signed request, retrying on 429 and 5xx responses."""
    url = f"{BASE_URL}{path}"
    signed_path = f"{BASE_PATH}{path}"

    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES):
        key_id, ts, sig = _sign(method, signed_path)
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "KALSHI-ACCESS-KEY": key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": sig,
        }
        try:
            resp = requests.request(
                method=method,
                url=url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(min(2**attempt, 8))
            continue

        if resp.status_code == 429:
            retry_after = float(resp.headers.get("Retry-After", min(2**attempt, 8)))
            time.sleep(retry_after)
            continue
        if 500 <= resp.status_code < 600:
            time.sleep(min(2**attempt, 8))
            continue
        if resp.status_code == 401:
            raise KalshiAPIError(
                f"unauthorized (401): {_safe_error_message(resp)}"
            )
        if resp.status_code == 403:
            raise KalshiAPIError(
                f"forbidden (403): {_safe_error_message(resp)}"
            )
        if resp.status_code == 404:
            raise KalshiAPIError(f"not found (404): {_safe_error_message(resp)}")
        if not resp.ok:
            raise KalshiAPIError(
                f"kalshi api error {resp.status_code}: {_safe_error_message(resp)}"
            )
        try:
            return resp.json() if resp.content else {}
        except ValueError as exc:
            raise KalshiAPIError(f"invalid JSON from kalshi: {exc}") from exc

    if last_exc is not None:
        raise KalshiAPIError(
            f"kalshi request failed after {MAX_RETRIES} attempts: {last_exc}"
        )
    raise KalshiAPIError(
        f"kalshi request failed after {MAX_RETRIES} attempts (rate limited or 5xx)"
    )


def _safe_error_message(resp: requests.Response) -> str:
    """Best-effort extraction of a server-supplied error message."""
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            for key in ("error", "message", "detail"):
                if key in payload and payload[key]:
                    return str(payload[key])
        return str(payload)
    except ValueError:
        return resp.text[:300] if resp.text else "(empty body)"


def login(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """No-op kept for CLI / harness compatibility.

    The RSA-PSS scheme signs each request individually — there is no
    session token to acquire. This function just verifies the key loads
    so callers get an immediate error if the credentials are wrong.
    """
    key_id, _ = _load_key()
    return {"key_id": key_id, "authenticated": True}


def logout() -> None:
    """Drop the cached private key (forces a reload on the next call)."""
    global _private_key, _key_id
    _private_key = None
    _key_id = None


def _ensure_auth() -> None:
    """Ensure the RSA key is loaded; safe to call repeatedly."""
    _load_key()


def get_market(ticker: str) -> dict[str, Any]:
    """Return key details for a single market identified by ``ticker``."""
    if not ticker:
        raise KalshiAPIError("ticker is required")
    _ensure_auth()
    data = _request("GET", f"/markets/{ticker.strip().upper()}")
    market = data.get("market") or data
    if not market:
        raise KalshiAPIError(f"market {ticker} not found in response")
    summary = _summarize_market(market)
    if not summary.get("ticker"):
        summary["ticker"] = ticker.strip().upper()
    return summary


def get_markets_by_keyword(keyword: str, limit: int = 50) -> list[dict[str, Any]]:
    """Search open markets by keyword in the title (client-side filter)."""
    if not keyword:
        raise KalshiAPIError("keyword is required")
    needle = keyword.strip().lower()
    matches: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0
    while pages < 10 and len(matches) < limit:
        params: dict[str, Any] = {"status": "open", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = _request("GET", "/markets", params=params)
        page = data.get("markets") or []
        for m in page:
            haystack = " ".join(
                str(m.get(k, "")) for k in ("ticker", "title", "subtitle", "category")
            ).lower()
            if needle in haystack:
                matches.append(_summarize_market(m))
                if len(matches) >= limit:
                    break
        cursor = data.get("cursor")
        if not cursor or not page:
            break
        pages += 1
    return matches


def get_all_open_markets(limit: int = 100) -> list[dict[str, Any]]:
    """Return open markets sorted by 24h volume (descending)."""
    _ensure_auth()
    markets: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0
    while pages < 10 and len(markets) < limit * 3:
        params: dict[str, Any] = {"status": "open", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = _request("GET", "/markets", params=params)
        page = data.get("markets") or []
        markets.extend(_summarize_market(m) for m in page)
        cursor = data.get("cursor")
        if not cursor or not page:
            break
        pages += 1
    markets.sort(key=lambda m: m.get("volume") or 0, reverse=True)
    return markets[:limit]


def _dollars_to_cents(value: Any) -> int | None:
    """Convert a string-or-numeric USD value to integer cents.

    Kalshi's current production API returns prices as USD strings with the
    ``_dollars`` suffix (e.g. ``"0.0320"`` for 3.2¢). We round to the nearest
    integer cent because the rest of the bot uses integer-cent prices.
    """
    if value is None:
        return None
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        return None


def _coerce_cents(m: dict[str, Any], cents_key: str, dollars_key: str) -> int | None:
    """Pick an integer-cent value from a Kalshi market dict.

    Tries the integer-cents field (older schema) first, then falls back to the
    string-dollars field (current schema).
    """
    if cents_key in m and m[cents_key] is not None:
        try:
            return int(m[cents_key])
        except (TypeError, ValueError):
            pass
    return _dollars_to_cents(m.get(dollars_key))


def _coerce_float(value: Any) -> float:
    """Parse a stringified float (e.g. ``volume_fp``) into a Python float."""
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _summarize_market(m: dict[str, Any]) -> dict[str, Any]:
    """Compress a verbose Kalshi market record into the fields we use.

    Handles both API schemas: the legacy integer-cents form (``yes_bid``,
    ``yes_ask``, ``volume``) and the current ``*_dollars`` / ``*_fp`` form.
    """
    volume_raw = m.get("volume")
    if volume_raw is None:
        volume_raw = m.get("volume_24h_fp") or m.get("volume_fp") or 0
    open_interest_raw = m.get("open_interest")
    if open_interest_raw is None:
        open_interest_raw = m.get("open_interest_fp") or 0
    return {
        "ticker": m.get("ticker"),
        "title": m.get("title") or m.get("subtitle") or "",
        "yes_bid": _coerce_cents(m, "yes_bid", "yes_bid_dollars"),
        "yes_ask": _coerce_cents(m, "yes_ask", "yes_ask_dollars"),
        "no_bid": _coerce_cents(m, "no_bid", "no_bid_dollars"),
        "no_ask": _coerce_cents(m, "no_ask", "no_ask_dollars"),
        "last_price": _coerce_cents(m, "last_price", "last_price_dollars"),
        "volume": int(_coerce_float(volume_raw)),
        "open_interest": int(_coerce_float(open_interest_raw)),
        "close_time": m.get("close_time"),
        "status": m.get("status"),
        "event_ticker": m.get("event_ticker"),
        "category": m.get("category"),
    }


def get_my_positions() -> list[dict[str, Any]]:
    """Return current portfolio positions from Kalshi."""
    _ensure_auth()
    data = _request("GET", "/portfolio/positions")
    positions = data.get("market_positions") or data.get("positions") or []
    out: list[dict[str, Any]] = []
    for p in positions:
        out.append(
            {
                "ticker": p.get("ticker") or p.get("market_ticker"),
                "position": p.get("position"),
                "market_exposure": p.get("market_exposure"),
                "realized_pnl": p.get("realized_pnl"),
                "total_traded": p.get("total_traded"),
                "fees_paid": p.get("fees_paid"),
                "resting_orders_count": p.get("resting_orders_count"),
            }
        )
    return out


def get_balance() -> dict[str, Any]:
    """Return the user's available Kalshi balance in cents."""
    _ensure_auth()
    data = _request("GET", "/portfolio/balance")
    return {
        "balance_cents": data.get("balance"),
        "payout": data.get("payout"),
        "raw": data,
    }


def place_order(
    ticker: str,
    side: str,
    action: str,
    contracts: int,
    price_cents: int,
    client_order_id: str | None = None,
) -> dict[str, Any]:
    """Place a limit order on Kalshi.

    ``side`` is ``yes`` or ``no``; ``action`` is ``buy`` or ``sell``;
    ``price_cents`` is the limit price in cents (1–99 inclusive).
    """
    ticker = (ticker or "").strip().upper()
    side = (side or "").strip().lower()
    action = (action or "").strip().lower()
    if side not in {"yes", "no"}:
        raise KalshiAPIError("side must be 'yes' or 'no'")
    if action not in {"buy", "sell"}:
        raise KalshiAPIError("action must be 'buy' or 'sell'")
    try:
        contracts = int(contracts)
        price_cents = int(price_cents)
    except (TypeError, ValueError) as exc:
        raise KalshiAPIError("contracts and price_cents must be integers") from exc
    if contracts <= 0:
        raise KalshiAPIError("contracts must be > 0")
    if not 1 <= price_cents <= 99:
        raise KalshiAPIError("price_cents must be between 1 and 99")
    _ensure_auth()
    body: dict[str, Any] = {
        "ticker": ticker,
        "side": side,
        "action": action,
        "count": contracts,
        "type": "limit",
        "client_order_id": client_order_id or f"signl-{int(time.time()*1000)}",
    }
    if side == "yes":
        body["yes_price"] = price_cents
    else:
        body["no_price"] = price_cents
    data = _request("POST", "/portfolio/orders", json_body=body)
    order = data.get("order") or data
    return {
        "order_id": order.get("order_id") or order.get("id"),
        "status": order.get("status"),
        "ticker": order.get("ticker", ticker),
        "side": order.get("side", side),
        "action": order.get("action", action),
        "count": order.get("count", contracts),
        "yes_price": order.get("yes_price"),
        "no_price": order.get("no_price"),
        "raw": order,
    }


def cancel_order(order_id: str) -> dict[str, Any]:
    """Cancel an open order by ID."""
    if not order_id:
        raise KalshiAPIError("order_id is required")
    _ensure_auth()
    data = _request("DELETE", f"/portfolio/orders/{order_id}")
    return {"order_id": order_id, "cancelled": True, "raw": data}


def get_order_status(order_id: str) -> dict[str, Any]:
    """Fetch the current status of an order by ID."""
    if not order_id:
        raise KalshiAPIError("order_id is required")
    _ensure_auth()
    data = _request("GET", f"/portfolio/orders/{order_id}")
    order = data.get("order") or data
    return {
        "order_id": order.get("order_id", order_id),
        "status": order.get("status"),
        "ticker": order.get("ticker"),
        "filled_count": order.get("filled_count"),
        "remaining_count": order.get("remaining_count"),
        "raw": order,
    }


def get_market_history(
    ticker: str, limit: int = 100, period_interval: int = 1
) -> list[dict[str, Any]]:
    """Return recent trade history for ``ticker``.

    Tries the candlestick endpoint first; falls back to recent trades.
    """
    if not ticker:
        raise KalshiAPIError("ticker is required")
    _ensure_auth()
    ticker = ticker.strip().upper()
    try:
        data = _request(
            "GET",
            f"/markets/{ticker}/candlesticks",
            params={"period_interval": period_interval, "limit": limit},
        )
        candles = data.get("candlesticks") or []
        if candles:
            return [
                {
                    "end_period_ts": c.get("end_period_ts"),
                    "yes_price_open": (c.get("yes_price") or {}).get("open"),
                    "yes_price_high": (c.get("yes_price") or {}).get("high"),
                    "yes_price_low": (c.get("yes_price") or {}).get("low"),
                    "yes_price_close": (c.get("yes_price") or {}).get("close"),
                    "volume": c.get("volume"),
                    "open_interest": c.get("open_interest"),
                }
                for c in candles
            ]
    except KalshiAPIError:
        pass
    data = _request("GET", "/markets/trades", params={"ticker": ticker, "limit": limit})
    trades = data.get("trades") or []
    return [
        {
            "trade_id": t.get("trade_id"),
            "ticker": t.get("ticker", ticker),
            "yes_price": t.get("yes_price"),
            "no_price": t.get("no_price"),
            "count": t.get("count"),
            "created_time": t.get("created_time"),
            "taker_side": t.get("taker_side"),
        }
        for t in trades
    ]


if __name__ == "__main__":
    import json
    import sys

    try:
        login()
        cmd = sys.argv[1] if len(sys.argv) > 1 else "balance"
        if cmd == "balance":
            print(json.dumps(get_balance(), indent=2, default=str))
        elif cmd == "market" and len(sys.argv) > 2:
            print(json.dumps(get_market(sys.argv[2]), indent=2, default=str))
        elif cmd == "search" and len(sys.argv) > 2:
            print(json.dumps(get_markets_by_keyword(sys.argv[2], limit=10), indent=2, default=str))
        elif cmd == "top":
            print(json.dumps(get_all_open_markets(limit=10), indent=2, default=str))
        elif cmd == "positions":
            print(json.dumps(get_my_positions(), indent=2, default=str))
        else:
            print(
                "usage: kalshi_client.py [balance|market TICKER|search KW|top|positions]"
            )
    except KalshiAPIError as exc:
        print(f"ERROR: {exc}")