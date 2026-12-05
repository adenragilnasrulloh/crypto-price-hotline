"""Local tools that Gemini can call during a voice conversation.

Crypto Price Hotline tools backed by the OKX public market API
(no API key required). Logic mirrors the proven GlanceTrade backend:
ticker endpoint, 10-second cache, 24h change from open24h, and
1H candles (limit 16) for the spoken trend.
"""

import json
import time
import urllib.request

OKX_BASE = "https://www.okx.com/api/v5/market"
CACHE_SECONDS = 10

SYMBOL_ALIASES = {
    "bitcoin": "BTC",
    "btc": "BTC",
    "ethereum": "ETH",
    "ether": "ETH",
    "eth": "ETH",
    "solana": "SOL",
    "sol": "SOL",
    "dogecoin": "DOGE",
    "doge": "DOGE",
    "ripple": "XRP",
    "xrp": "XRP",
    "cardano": "ADA",
    "ada": "ADA",
    "litecoin": "LTC",
    "ltc": "LTC",
}

DISPLAY_NAMES = {
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
    "SOL": "Solana",
    "DOGE": "Dogecoin",
    "XRP": "XRP",
    "ADA": "Cardano",
    "LTC": "Litecoin",
}

WATCHLIST = ["BTC", "ETH", "SOL"]

_cache = {}


def _normalize_symbol(symbol: str) -> str:
    """Turn a spoken name or ticker into an OKX instrument id like BTC-USDT."""
    raw = symbol.strip().lower().replace(" ", "")
    if raw in SYMBOL_ALIASES:
        base = SYMBOL_ALIASES[raw]
    elif raw.endswith("-usdt"):
        base = raw[:-5].upper()
    else:
        base = raw.upper()
    return f"{base}-USDT"


def _display_name(inst_id: str) -> str:
    base = inst_id.split("-")[0]
    return DISPLAY_NAMES.get(base, base)


def _fetch_json(url: str) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": "CryptoPriceHotline/0.1"}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def _fetch_ticker(inst_id: str) -> dict:
    now = time.time()
    cached = _cache.get(inst_id)
    if cached and now - cached["at"] < CACHE_SECONDS:
        return cached["data"]
    payload = _fetch_json(f"{OKX_BASE}/ticker?instId={inst_id}")
    rows = payload.get("data") or []
    if not rows:
        raise ValueError(f"No OKX ticker data for {inst_id}")
    t = rows[0]
    last = float(t["last"])
    open24h = float(t["open24h"])
    data = {
        "instId": inst_id,
        "last": last,
        "open24h": open24h,
        "high24h": float(t["high24h"]),
        "low24h": float(t["low24h"]),
        "changePct24h": ((last - open24h) / open24h * 100) if open24h > 0 else 0.0,
    }
    _cache[inst_id] = {"at": now, "data": data}
    return data


def _fetch_closes(inst_id: str) -> list:
    payload = _fetch_json(f"{OKX_BASE}/candles?instId={inst_id}&bar=1H&limit=16")
    rows = payload.get("data") or []
    # OKX returns newest first; reverse to chronological closes (index 4).
    return [float(r[4]) for r in rows][::-1]


def _fmt_price(value: float) -> str:
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 1:
        return f"{value:,.2f}"
    return f"{value:.4f}"


def _fmt_change(pct: float) -> str:
    direction = "up" if pct >= 0 else "down"
    return f"{direction} {abs(pct):.1f} percent"


def get_price(symbol: str) -> str:
    """Get the live price of a cryptocurrency.

    Args:
        symbol: Coin name or ticker the caller asked about, such as
            Bitcoin, BTC, Ethereum, ETH, Solana, SOL, or any OKX
            USDT pair symbol like DOGE.

    Returns:
        A voice-friendly sentence with the last price, 24-hour change,
        and 24-hour high and low in US dollars.
    """
    print(f"Tool called: get_price(symbol={symbol})")
    inst_id = _normalize_symbol(symbol)
    try:
        t = _fetch_ticker(inst_id)
    except Exception:
        return (
            f"I could not fetch a live price for {symbol} right now. "
            "Please try another coin, like Bitcoin, Ethereum, or Solana."
        )
    name = _display_name(inst_id)
    return (
        f"{name} is trading at {_fmt_price(t['last'])} dollars, "
        f"{_fmt_change(t['changePct24h'])} over the last 24 hours. "
        f"The 24-hour high is {_fmt_price(t['high24h'])} dollars "
        f"and the low is {_fmt_price(t['low24h'])} dollars."
    )


def get_watchlist() -> str:
    """Get a spoken summary of the caller's watchlist: Bitcoin, Ethereum, and Solana.

    Returns:
        A voice-friendly summary with the live price and 24-hour change
        for each watchlist coin.
    """
    print("Tool called: get_watchlist()")
    parts = []
    for base in WATCHLIST:
        inst_id = f"{base}-USDT"
        try:
            t = _fetch_ticker(inst_id)
        except Exception:
            parts.append(f"{_display_name(inst_id)} is unavailable right now")
            continue
        parts.append(
            f"{_display_name(inst_id)} at {_fmt_price(t['last'])} dollars, "
            f"{_fmt_change(t['changePct24h'])}"
        )
    return "Here is your watchlist. " + ". ".join(parts) + "."


def get_trend(symbol: str) -> str:
    """Get the recent price trend of a cryptocurrency over the last 16 hours.

    Args:
        symbol: Coin name or ticker the caller asked about, such as
            Bitcoin, BTC, Ethereum, ETH, Solana, SOL, or any OKX
            USDT pair symbol like DOGE.

    Returns:
        A voice-friendly sentence describing whether the coin has been
        rising, falling, or moving sideways over the last 16 hours.
    """
    print(f"Tool called: get_trend(symbol={symbol})")
    inst_id = _normalize_symbol(symbol)
    try:
        closes = _fetch_closes(inst_id)
    except Exception:
        return (
            f"I could not fetch trend data for {symbol} right now. "
            "Please try another coin, like Bitcoin, Ethereum, or Solana."
        )
    if len(closes) < 2:
        return f"I do not have enough recent data to describe the trend for {symbol}."
    first, last = closes[0], closes[-1]
    pct = ((last - first) / first * 100) if first > 0 else 0.0
    up_hours = sum(1 for a, b in zip(closes, closes[1:]) if b > a)
    total = len(closes) - 1
    if pct > 1:
        mood = "climbing"
    elif pct < -1:
        mood = "sliding"
    else:
        mood = "moving sideways"
    name = _display_name(inst_id)
    return (
        f"Over the last 16 hours, {name} has been {mood}, "
        f"{_fmt_change(pct)} overall, rising in {up_hours} of the last {total} hours. "
        f"It is now at {_fmt_price(last)} dollars."
    )
