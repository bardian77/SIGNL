"""News-aware sentiment analysis for Kalshi markets via NVIDIA Nemotron.

The OpenAI-compatible NVIDIA endpoint (``integrate.api.nvidia.com``) is used
for the LLM call. News headlines are gathered through Google News' public RSS
feed so that this module can run standalone; in the OpenClaw runtime the
parent skill can override ``search_news`` by passing pre-fetched headlines
straight into ``analyze_sentiment``.
"""

from __future__ import annotations

import html
import json
import os
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote_plus

import requests
from dotenv import load_dotenv
from openai import OpenAI

from kalshi_client import KalshiAPIError, get_market

load_dotenv()

NVIDIA_BASE_URL = os.environ.get(
    "NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"
)
NVIDIA_MODEL = os.environ.get(
    "NVIDIA_MODEL", "nvidia/nemotron-3-super-120b-a12b"
)
NVIDIA_API_KEY_ENV = "NVIDIA_API_KEY"
NEWS_USER_AGENT = (
    "Mozilla/5.0 (compatible; signl-bot/1.0; +https://example.com/signl)"
)


def _llm_client() -> OpenAI:
    """Construct an OpenAI client pointed at the NVIDIA endpoint."""
    api_key = os.environ.get(NVIDIA_API_KEY_ENV)
    if not api_key:
        raise RuntimeError(
            f"{NVIDIA_API_KEY_ENV} is not set; cannot call Nemotron"
        )
    return OpenAI(base_url=NVIDIA_BASE_URL, api_key=api_key)


def search_news(market_title: str, max_results: int = 10) -> list[dict[str, str]]:
    """Return up to ``max_results`` recent headlines for ``market_title``.

    Uses the public Google News RSS feed (no API key required). When called
    from OpenClaw, the harness's web-search tool can pre-populate this list
    and the function will simply return what is passed in via the optional
    ``headlines`` argument in ``analyze_sentiment``.
    """
    if not market_title:
        return []
    query = quote_plus(market_title.strip())
    url = (
        f"https://news.google.com/rss/search?q={query}"
        "&hl=en-US&gl=US&ceid=US:en"
    )
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": NEWS_USER_AGENT},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException:
        return []
    return _parse_google_news_rss(resp.text, max_results)


def _parse_google_news_rss(body: str, max_results: int) -> list[dict[str, str]]:
    """Parse Google News RSS into ``{title, snippet, url}`` dicts.

    Title strings come back as ``"Article headline - Publisher"``; we split
    the publisher off and use it as the snippet, since the RSS description
    field is just an HTML anchor wrapper.
    """
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return []

    out: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""

        title, snippet = raw_title, source
        if snippet and raw_title.endswith(f" - {snippet}"):
            title = raw_title[: -(len(snippet) + 3)].strip()
        elif not snippet and " - " in raw_title:
            head, _, tail = raw_title.rpartition(" - ")
            title, snippet = head.strip(), tail.strip()

        if title:
            out.append({
                "title": html.unescape(title),
                "snippet": html.unescape(snippet),
                "url": link,
            })
        if len(out) >= max_results:
            break
    return out


_PROMPT_SYSTEM = (
    "You are signl, a quantitative analyst that estimates the probability that "
    "a Kalshi prediction market resolves YES. You weigh recent news headlines, "
    "the current market price, and base rates. CRITICAL: your entire reply must "
    "be a single JSON object. Begin your response with '{' and end with '}'. "
    "Do NOT write any analysis, planning, or commentary before or after the JSON. "
    "Do NOT use markdown code fences."
)

_PROMPT_TEMPLATE = """Estimate the probability that the following Kalshi market resolves YES.

Market ticker: {ticker}
Market title:  {title}
Current YES price (cents, 0-100 = implied probability %): {price}

Recent news context (numbered headlines):
{news_block}

Respond with ONLY a JSON object with this exact shape:
{{
  "probability": <integer 0-100>,
  "confidence": "low" | "medium" | "high",
  "key_factors": [<short string>, ...],
  "recommended_action": "buy_yes" | "buy_no" | "hold",
  "reasoning": "<2-3 sentences>",
  "headline_scores": [
    {{"i": <headline number from above>, "score": <integer 0-100>, "label": "bullish" | "bearish" | "neutral"}},
    ...
  ]
}}

Rules:
- probability is YOUR estimate, independent of the market price.
- recommended_action: "buy_yes" if probability is meaningfully greater than the
  implied market probability; "buy_no" if meaningfully lower; otherwise "hold".
- key_factors should list 2-5 concise drivers from the news above.
- headline_scores must include one entry per numbered headline above. "score"
  is how strongly that headline points toward a YES resolution: 0 = strongly
  bearish, 50 = neutral, 100 = strongly bullish. "label" follows from score
  (>=60 bullish, <=40 bearish, else neutral). Use the same "i" numbers shown.
- If there are no headlines, return "headline_scores": [].
- Output JSON only. No prose before or after."""


def _format_news_block(headlines: list[dict[str, str]]) -> str:
    """Render headlines as a numbered list for the prompt."""
    if not headlines:
        return "(no recent news found)"
    lines: list[str] = []
    for i, h in enumerate(headlines[:10], start=1):
        title = (h.get("title") or "").strip()
        snippet = (h.get("snippet") or "").strip()
        if snippet:
            lines.append(f"{i}. {title} — {snippet}")
        else:
            lines.append(f"{i}. {title}")
    return "\n".join(lines)


def _extract_json(text: str) -> dict[str, Any]:
    """Pull a JSON object out of the model's reply.

    Tolerates: (a) markdown fences, (b) chain-of-thought prose before the
    object, (c) trailing prose, (d) truncated output where the closing brace
    is missing. For (d) we walk the braces forward from the first '{' and
    attempt to close any unbalanced braces / brackets.
    """
    if not text:
        raise ValueError("empty model response")

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))

    first = text.find("{")
    if first == -1:
        raise ValueError(f"no JSON object found in model output: {text[:200]!r}")

    # Try the simple case: balanced { ... } from `first` to the last `}`.
    last = text.rfind("}")
    if last > first:
        try:
            return json.loads(text[first : last + 1])
        except json.JSONDecodeError:
            pass

    # Fallback: scan forward from `first`, track string state + brace/bracket
    # depth, and pad any unclosed structures so json.loads can recover the
    # prefix it received before the model got truncated by max_tokens.
    body = text[first:]
    stack: list[str] = []
    in_string = False
    escape = False
    last_complete = -1  # index in `body` of last position where stack is empty
    for idx, ch in enumerate(body):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if stack and stack[-1] == ch:
                stack.pop()
                if not stack:
                    last_complete = idx

    if last_complete >= 0:
        return json.loads(body[: last_complete + 1])

    # Still unbalanced — pad with the closers we owe, in reverse, plus close
    # any open string. This is a best-effort recovery for truncated output.
    padded = body
    if in_string:
        padded += '"'
    while stack:
        padded += stack.pop()
    return json.loads(padded)


def _label_from_score(score: int) -> str:
    if score >= 60:
        return "bullish"
    if score <= 40:
        return "bearish"
    return "neutral"


def _validate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Coerce and validate the JSON returned by Nemotron."""
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object from the model")
    try:
        prob = int(payload.get("probability"))
    except (TypeError, ValueError) as exc:
        raise ValueError("probability must be an integer 0-100") from exc
    if not 0 <= prob <= 100:
        raise ValueError("probability must be between 0 and 100")
    confidence = str(payload.get("confidence", "")).lower()
    if confidence not in {"low", "medium", "high"}:
        confidence = "low"
    action = str(payload.get("recommended_action", "")).lower()
    if action not in {"buy_yes", "buy_no", "hold"}:
        action = "hold"
    factors = payload.get("key_factors") or []
    if not isinstance(factors, list):
        factors = [str(factors)]
    factors = [str(f).strip() for f in factors if str(f).strip()][:5]
    reasoning = str(payload.get("reasoning") or "").strip()

    headline_scores_raw = payload.get("headline_scores") or []
    headline_scores: list[dict[str, Any]] = []
    if isinstance(headline_scores_raw, list):
        for entry in headline_scores_raw:
            if not isinstance(entry, dict):
                continue
            try:
                idx = int(entry.get("i"))
                score = int(entry.get("score"))
            except (TypeError, ValueError):
                continue
            score = max(0, min(100, score))
            label = str(entry.get("label") or "").lower()
            if label not in {"bullish", "bearish", "neutral"}:
                label = _label_from_score(score)
            headline_scores.append({"i": idx, "score": score, "label": label})

    return {
        "probability": prob,
        "confidence": confidence,
        "key_factors": factors,
        "recommended_action": action,
        "reasoning": reasoning,
        "headline_scores": headline_scores,
    }


def analyze_sentiment(
    market_title: str,
    market_ticker: str,
    yes_price_cents: int | None,
    headlines: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Send the market + news context to Nemotron and return a structured dict.

    Returns a dict containing ``probability``, ``confidence``, ``key_factors``,
    ``recommended_action``, ``reasoning``, plus a top-level ``error`` key when
    something goes wrong.
    """
    if not market_title:
        return {"error": "market_title is required"}
    headlines = headlines or []
    try:
        price_value: Any = (
            int(yes_price_cents) if yes_price_cents is not None else "unknown"
        )
    except (TypeError, ValueError):
        price_value = "unknown"
    prompt = _PROMPT_TEMPLATE.format(
        ticker=market_ticker or "(unknown)",
        title=market_title,
        price=price_value,
        news_block=_format_news_block(headlines),
    )
    try:
        client = _llm_client()
        completion = client.chat.completions.create(
            model=NVIDIA_MODEL,
            messages=[
                {"role": "system", "content": _PROMPT_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=2000,
        )
    except Exception as exc:
        return {"error": f"nemotron request failed: {exc}"}

    try:
        text = completion.choices[0].message.content or ""
        payload = _extract_json(text)
        result = _validate_payload(payload)
    except Exception as exc:
        return {
            "error": f"could not parse model response: {exc}",
            "raw_response": getattr(
                completion.choices[0].message, "content", ""
            )
            if getattr(completion, "choices", None)
            else "",
        }

    result["model"] = NVIDIA_MODEL
    result["headlines_used"] = len(headlines)
    return result


def get_full_analysis(ticker: str) -> dict[str, Any]:
    """End-to-end analysis: fetch market, search news, call Nemotron."""
    if not ticker:
        return {"error": "ticker is required"}
    try:
        market = get_market(ticker)
    except KalshiAPIError as exc:
        return {"error": f"could not fetch market: {exc}", "ticker": ticker}

    yes_price = market.get("yes_ask") or market.get("last_price") or market.get(
        "yes_bid"
    )
    headlines = search_news(market.get("title") or ticker)
    sentiment = analyze_sentiment(
        market_title=market.get("title") or ticker,
        market_ticker=market.get("ticker") or ticker,
        yes_price_cents=yes_price,
        headlines=headlines,
    )
    return {
        "ticker": market.get("ticker") or ticker.upper(),
        "title": market.get("title"),
        "yes_bid": market.get("yes_bid"),
        "yes_ask": market.get("yes_ask"),
        "no_bid": market.get("no_bid"),
        "no_ask": market.get("no_ask"),
        "volume": market.get("volume"),
        "close_time": market.get("close_time"),
        "status": market.get("status"),
        "yes_price_used": yes_price,
        "headlines": headlines,
        "sentiment": sentiment,
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python sentiment.py <TICKER>")
        sys.exit(1)
    print(json.dumps(get_full_analysis(sys.argv[1]), indent=2, default=str))
