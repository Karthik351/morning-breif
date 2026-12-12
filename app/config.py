"""Load and validate the root config.yaml file."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"

_TICKER_RE = re.compile(r"^[A-Za-z0-9.^=\-]{1,16}$")
_MAX_FEEDS = 20
_MAX_TICKERS = 24
_MAX_LINKS = 24


@dataclass(frozen=True)
class LocationConfig:
    name: str
    latitude: float
    longitude: float
    timezone: str


@dataclass(frozen=True)
class TickerConfig:
    symbol: str
    label: str


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str
    category: str


@dataclass(frozen=True)
class LinkConfig:
    label: str
    href: str


@dataclass(frozen=True)
class AppConfig:
    location: LocationConfig
    ttl_seconds: int
    request_timeout_seconds: float
    tickers: tuple[TickerConfig, ...]
    feeds: tuple[FeedConfig, ...]
    links: tuple[LinkConfig, ...]
    mtime_ns: int


_cached: AppConfig | None = None


def _require_mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def _safe_http_url(value: str, label: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{label} must be an http(s) URL")
    if parsed.username or parsed.password:
        raise ValueError(f"{label} must not include credentials")
    return value.strip()


def _load_location(raw: dict[str, Any]) -> LocationConfig:
    name = str(raw.get("name") or "Home").strip() or "Home"
    try:
        latitude = float(raw["latitude"])
        longitude = float(raw["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("location.latitude and location.longitude are required numbers") from exc
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("location coordinates are out of range")
    timezone = str(raw.get("timezone") or "UTC").strip() or "UTC"
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone: {timezone}") from exc
    return LocationConfig(name=name[:80], latitude=latitude, longitude=longitude, timezone=timezone)


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    """Return the parsed config, rereading the file when it changes on disk."""
    global _cached
    resolved = path.resolve()
    if resolved != CONFIG_PATH.resolve():
        raise ValueError("config path is fixed")
    stat = resolved.stat()
    if _cached is not None and _cached.mtime_ns == stat.st_mtime_ns:
        return _cached

    raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    data = _require_mapping(raw, "config.yaml")
    location = _load_location(_require_mapping(data.get("location") or {}, "location"))

    cache = data.get("cache") or {}
    if not isinstance(cache, dict):
        raise ValueError("cache must be a mapping")
    ttl_seconds = int(cache.get("ttl_seconds", 1800))
    if ttl_seconds < 30 or ttl_seconds > 86_400:
        raise ValueError("cache.ttl_seconds must be between 30 and 86400")

    timeout = float(data.get("request_timeout_seconds", 8))
    if timeout < 2 or timeout > 30:
        raise ValueError("request_timeout_seconds must be between 2 and 30")

    tickers: list[TickerConfig] = []
    for index, item in enumerate(data.get("tickers") or []):
        row = _require_mapping(item, f"tickers[{index}]")
        symbol = str(row.get("symbol") or "").strip().upper()
        if not _TICKER_RE.fullmatch(symbol):
            raise ValueError(f"invalid ticker symbol: {symbol or '(empty)'}")
        label = str(row.get("label") or symbol).strip()[:40] or symbol
        tickers.append(TickerConfig(symbol=symbol, label=label))
    if len(tickers) > _MAX_TICKERS:
        raise ValueError(f"at most {_MAX_TICKERS} tickers are allowed")

    feeds: list[FeedConfig] = []
    for index, item in enumerate(data.get("feeds") or []):
        row = _require_mapping(item, f"feeds[{index}]")
        name = str(row.get("name") or f"Feed {index + 1}").strip()[:60]
        url = _safe_http_url(str(row.get("url") or ""), f"feeds[{index}].url")
        category = str(row.get("category") or "News").strip()[:32] or "News"
        feeds.append(FeedConfig(name=name or f"Feed {index + 1}", url=url, category=category))
    if len(feeds) > _MAX_FEEDS:
        raise ValueError(f"at most {_MAX_FEEDS} feeds are allowed")

    links: list[LinkConfig] = []
    for index, item in enumerate(data.get("links") or []):
        row = _require_mapping(item, f"links[{index}]")
        label = str(row.get("label") or "Link").strip()[:40] or "Link"
        href = _safe_http_url(str(row.get("href") or ""), f"links[{index}].href")
        links.append(LinkConfig(label=label, href=href))
    if len(links) > _MAX_LINKS:
        raise ValueError(f"at most {_MAX_LINKS} links are allowed")

    _cached = AppConfig(
        location=location,
        ttl_seconds=ttl_seconds,
        request_timeout_seconds=timeout,
        tickers=tuple(tickers),
        feeds=tuple(feeds),
        links=tuple(links),
        mtime_ns=stat.st_mtime_ns,
    )
    return _cached
