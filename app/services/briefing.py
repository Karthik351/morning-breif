"""Assemble the morning briefing, using the SQLite cache unless forced."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx

from app.config import AppConfig, load_config
from app.db import cache_get, cache_set, get_priorities, list_archive
from app.services.markets import fetch_markets
from app.services.news import fetch_news
from app.services.weather import fetch_weather

Fetcher = Callable[[httpx.AsyncClient, AppConfig], Awaitable[dict[str, Any]]]


def today_key(config: AppConfig) -> str:
    return datetime.now(ZoneInfo(config.location.timezone)).date().isoformat()


async def _cached_fetch(
    client: httpx.AsyncClient,
    config: AppConfig,
    cache_key: str,
    fetcher: Fetcher,
    *,
    force: bool,
) -> dict[str, Any]:
    if not force:
        hit = cache_get(cache_key, config.ttl_seconds)
        if hit is not None:
            payload, fetched_at, _stale = hit
            return {
                "ok": bool(payload.get("ok", True)),
                "error": payload.get("error"),
                "stale": False,
                "cached": True,
                "fetched_at": fetched_at,
                "data": payload,
            }

    try:
        payload = await asyncio.wait_for(
            fetcher(client, config),
            timeout=config.request_timeout_seconds * 2 + 2,
        )
        fetched_at = cache_set(cache_key, payload)
        return {
            "ok": bool(payload.get("ok", True)),
            "error": payload.get("error"),
            "stale": False,
            "cached": False,
            "fetched_at": fetched_at,
            "data": payload,
        }
    except Exception as exc:  # noqa: BLE001 - widget isolation
        stale = cache_get(cache_key, config.ttl_seconds, allow_stale=True)
        if stale is not None:
            payload, fetched_at, _is_stale = stale
            return {
                "ok": False,
                "error": f"{exc}. Showing the last cached copy.",
                "stale": True,
                "cached": True,
                "fetched_at": fetched_at,
                "data": payload,
            }
        return {
            "ok": False,
            "error": str(exc)[:240],
            "stale": False,
            "cached": False,
            "fetched_at": None,
            "data": None,
        }


def _widget(result: dict[str, Any], empty: dict[str, Any]) -> dict[str, Any]:
    data = result.get("data") if isinstance(result.get("data"), dict) else empty
    return {
        **data,
        "ok": result["ok"],
        "error": result.get("error"),
        "stale": result.get("stale", False),
        "cached": result.get("cached", False),
        "fetched_at": result.get("fetched_at"),
    }


async def build_briefing(*, force: bool = False) -> dict[str, Any]:
    started = time.perf_counter()
    config = load_config()
    timeout = httpx.Timeout(config.request_timeout_seconds)
    location = config.location
    weather_key = f"weather:{location.latitude:.4f}:{location.longitude:.4f}:{location.timezone}"
    market_key = "markets:" + ",".join(ticker.symbol for ticker in config.tickers)
    news_key = "news:" + ",".join(feed.url for feed in config.feeds)

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        weather_result, markets_result, news_result = await asyncio.gather(
            _cached_fetch(client, config, weather_key, fetch_weather, force=force),
            _cached_fetch(client, config, market_key, fetch_markets, force=force),
            _cached_fetch(client, config, news_key, fetch_news, force=force),
        )

    day = today_key(config)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    weather = _widget(weather_result, {"hours": [], "label": None})
    markets = _widget(markets_result, {"items": []})
    news = _widget(news_result, {"feeds": [], "items": [], "categories": []})

    return {
        "generated_at": datetime.now(ZoneInfo(location.timezone)).isoformat(),
        "elapsed_ms": elapsed_ms,
        "force": force,
        "ttl_seconds": config.ttl_seconds,
        "from_cache": bool(
            weather_result.get("cached") and markets_result.get("cached") and news_result.get("cached") and not force
        ),
        "location": {
            "name": location.name,
            "latitude": location.latitude,
            "longitude": location.longitude,
            "timezone": location.timezone,
        },
        "weather": weather,
        "markets": markets,
        "news": news,
        "links": [{"label": link.label, "href": link.href} for link in config.links],
        "priorities": {
            "day": day,
            "items": get_priorities(day),
            "archive": list_archive(day),
        },
    }
