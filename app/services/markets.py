"""Daily prices from Yahoo Finance, with yfinance as a fallback."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.config import AppConfig, TickerConfig

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MorningBriefing/1.0; local dashboard)",
    "Accept": "application/json",
}
_CHART_HOSTS = (
    "https://query1.finance.yahoo.com/v8/finance/chart/",
    "https://query2.finance.yahoo.com/v8/finance/chart/",
)


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _previous_close(meta: dict[str, Any], closes: list[Any]) -> float | None:
    cleaned = [_number(item) for item in closes]
    present = [item for item in cleaned if item is not None]
    price = _number(meta.get("regularMarketPrice"))
    if len(present) >= 2 and price is not None and abs(present[-1] - price) < max(0.05, abs(price) * 0.002):
        return present[-2]
    if len(present) >= 2:
        return present[-2] if price is not None and abs((present[-1] or 0) - price) < 1e-6 else present[-1]
    chart_prev = _number(meta.get("chartPreviousClose")) or _number(meta.get("previousClose"))
    if chart_prev is not None:
        return chart_prev
    return present[0] if present else None


def _quote_from_chart(ticker: TickerConfig, payload: dict[str, Any]) -> dict[str, Any]:
    result = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not isinstance(result, dict):
        error = ((payload.get("chart") or {}).get("error") or {}).get("description")
        raise RuntimeError(error or f"no chart data for {ticker.symbol}")
    meta = result.get("meta") or {}
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = list(quote.get("close") or [])
    price = _number(meta.get("regularMarketPrice"))
    if price is None:
        for close in reversed(closes):
            price = _number(close)
            if price is not None:
                break
    previous = _previous_close(meta, closes)
    change = None
    change_pct = None
    if price is not None and previous not in (None, 0):
        change = price - previous
        change_pct = (change / previous) * 100
    return {
        "symbol": ticker.symbol,
        "label": ticker.label,
        "name": meta.get("shortName") or meta.get("longName") or ticker.label,
        "price": price,
        "previous_close": previous,
        "change": change,
        "change_pct": change_pct,
        "currency": meta.get("currency") or "USD",
        "exchange": meta.get("exchangeName"),
        "ok": price is not None,
        "error": None if price is not None else "price unavailable",
        "source": "yahoo-chart",
    }


async def _fetch_chart(client: httpx.AsyncClient, ticker: TickerConfig) -> dict[str, Any]:
    last_error: Exception | None = None
    for host in _CHART_HOSTS:
        try:
            response = await client.get(
                f"{host}{ticker.symbol}",
                params={"interval": "1d", "range": "5d"},
                headers=_HEADERS,
            )
            response.raise_for_status()
            return _quote_from_chart(ticker, response.json())
        except Exception as exc:  # noqa: BLE001 - try the next public host
            last_error = exc
    raise RuntimeError(str(last_error) if last_error else f"quote failed for {ticker.symbol}")


def _yfinance_quote(ticker: TickerConfig) -> dict[str, Any]:
    import yfinance as yf

    history = yf.Ticker(ticker.symbol).history(period="5d", interval="1d", auto_adjust=False)
    if history is None or history.empty:
        raise RuntimeError(f"yfinance returned no rows for {ticker.symbol}")
    closes = [float(value) for value in history["Close"].tolist() if value == value]
    if not closes:
        raise RuntimeError(f"yfinance returned no closes for {ticker.symbol}")
    price = closes[-1]
    previous = closes[-2] if len(closes) > 1 else None
    change = None if previous in (None, 0) else price - previous
    change_pct = None if change is None or previous in (None, 0) else (change / previous) * 100
    return {
        "symbol": ticker.symbol,
        "label": ticker.label,
        "name": ticker.label,
        "price": price,
        "previous_close": previous,
        "change": change,
        "change_pct": change_pct,
        "currency": "USD",
        "exchange": None,
        "ok": True,
        "error": None,
        "source": "yfinance",
    }


async def _one_quote(client: httpx.AsyncClient, ticker: TickerConfig) -> dict[str, Any]:
    try:
        return await _fetch_chart(client, ticker)
    except Exception as chart_error:  # noqa: BLE001
        try:
            return await asyncio.to_thread(_yfinance_quote, ticker)
        except Exception as fallback_error:  # noqa: BLE001
            return {
                "symbol": ticker.symbol,
                "label": ticker.label,
                "name": ticker.label,
                "price": None,
                "previous_close": None,
                "change": None,
                "change_pct": None,
                "currency": None,
                "exchange": None,
                "ok": False,
                "error": f"{chart_error}; {fallback_error}",
                "source": None,
            }


async def fetch_markets(client: httpx.AsyncClient, config: AppConfig) -> dict[str, Any]:
    if not config.tickers:
        return {"items": [], "ok": True, "error": None}
    items = await asyncio.gather(*[_one_quote(client, ticker) for ticker in config.tickers])
    failed = [item["symbol"] for item in items if not item.get("ok")]
    return {
        "items": list(items),
        "ok": len(failed) < len(items),
        "error": None if not failed else "Unavailable: " + ", ".join(failed),
    }
