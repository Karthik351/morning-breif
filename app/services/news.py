"""Fetch, parse, deduplicate, and sort configured RSS and Atom feeds."""

from __future__ import annotations

import asyncio
import calendar
import html
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse, urlunparse

import feedparser
import httpx

from app.config import AppConfig, FeedConfig

_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_HEADERS = {
    "User-Agent": "MorningBriefing/1.0 (local RSS reader)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
}
_MAX_ITEMS_PER_FEED = 25
_MAX_ITEMS = 80


def _plain(value: str | None, limit: int) -> str:
    if not value:
        return ""
    text = html.unescape(_TAG_RE.sub(" ", value))
    text = _SPACE_RE.sub(" ", text).strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def _safe_link(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return value.strip()


def _canonical(link: str | None) -> str:
    if not link:
        return ""
    parsed = urlparse(link)
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(("https", host, path, "", "", ""))


def _published(entry: Any) -> tuple[str | None, float]:
    parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if parsed:
        try:
            stamp = float(calendar.timegm(parsed))
            return datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat(), stamp
        except (OverflowError, OSError, ValueError, TypeError):
            pass
    raw = getattr(entry, "published", None) or getattr(entry, "updated", None)
    if isinstance(raw, str) and raw.strip():
        try:
            moment = parsedate_to_datetime(raw)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone(timezone.utc).isoformat(), moment.timestamp()
        except (TypeError, ValueError, OverflowError):
            return raw.strip()[:40], 0.0
    return None, 0.0


async def _fetch_feed(client: httpx.AsyncClient, feed: FeedConfig) -> dict[str, Any]:
    response = await client.get(feed.url, headers=_HEADERS, follow_redirects=True)
    response.raise_for_status()
    parsed = feedparser.parse(response.content)
    if getattr(parsed, "bozo", False) and not parsed.entries:
        reason = getattr(parsed, "bozo_exception", None)
        raise RuntimeError(str(reason) if reason else "feed could not be parsed")

    items: list[dict[str, Any]] = []
    for entry in parsed.entries[:_MAX_ITEMS_PER_FEED]:
        link = _safe_link(getattr(entry, "link", None))
        title = _plain(getattr(entry, "title", None), 180) or "Untitled"
        published_at, published_ts = _published(entry)
        summary = _plain(getattr(entry, "summary", None) or getattr(entry, "description", None), 220)
        items.append(
            {
                "title": title,
                "link": link,
                "summary": summary,
                "published_at": published_at,
                "published_ts": published_ts,
                "source": feed.name,
                "category": feed.category,
            }
        )
    return {
        "name": feed.name,
        "category": feed.category,
        "ok": True,
        "error": None,
        "count": len(items),
        "items": items,
    }


async def fetch_news(client: httpx.AsyncClient, config: AppConfig) -> dict[str, Any]:
    if not config.feeds:
        return {"feeds": [], "items": [], "categories": [], "ok": True, "error": None}

    results = await asyncio.gather(
        *[_fetch_feed(client, feed) for feed in config.feeds],
        return_exceptions=True,
    )

    feed_status: list[dict[str, Any]] = []
    collected: list[dict[str, Any]] = []
    for feed, result in zip(config.feeds, results, strict=True):
        if isinstance(result, Exception):
            feed_status.append(
                {
                    "name": feed.name,
                    "category": feed.category,
                    "ok": False,
                    "error": (str(result).strip() or result.__class__.__name__)[:180],
                    "count": 0,
                }
            )
            continue
        feed_status.append(
            {
                "name": result["name"],
                "category": result["category"],
                "ok": True,
                "error": None,
                "count": result["count"],
            }
        )
        collected.extend(result["items"])

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in collected:
        key = _canonical(item.get("link")) or f"{item['source']}:{item['title'].lower()}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)

    unique.sort(key=lambda item: item.get("published_ts") or 0, reverse=True)
    trimmed = unique[:_MAX_ITEMS]
    for item in trimmed:
        item.pop("published_ts", None)

    categories = sorted({feed.category for feed in config.feeds})
    failed = [feed["name"] for feed in feed_status if not feed["ok"]]
    return {
        "feeds": feed_status,
        "items": trimmed,
        "categories": categories,
        "ok": bool(trimmed) or not failed,
        "error": None if not failed else "Feed errors: " + ", ".join(failed),
    }
