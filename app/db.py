"""SQLite cache and daily priority storage."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "briefing.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache_entries (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    fetched_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS priorities (
    day TEXT NOT NULL,
    slot INTEGER NOT NULL CHECK (slot BETWEEN 1 AND 3),
    text TEXT NOT NULL DEFAULT '',
    done INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (day, slot)
);

CREATE TABLE IF NOT EXISTS priority_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    slot INTEGER NOT NULL,
    text TEXT NOT NULL,
    done INTEGER NOT NULL,
    archived_at REAL NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def init_db() -> None:
    with connect() as connection:
        connection.executescript(_SCHEMA)


def cache_get(cache_key: str, ttl_seconds: int, *, allow_stale: bool = False) -> tuple[Any, float, bool] | None:
    """Return (payload, fetched_at, stale) or None when nothing usable is stored."""
    with connect() as connection:
        row = connection.execute(
            "SELECT payload, fetched_at FROM cache_entries WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if row is None:
        return None
    fetched_at = float(row["fetched_at"])
    age = time.time() - fetched_at
    stale = age > ttl_seconds
    if stale and not allow_stale:
        return None
    return json.loads(row["payload"]), fetched_at, stale


def cache_set(cache_key: str, payload: Any) -> float:
    fetched_at = time.time()
    encoded = json.dumps(payload, separators=(",", ":"))
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO cache_entries (cache_key, payload, fetched_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload = excluded.payload,
                fetched_at = excluded.fetched_at
            """,
            (cache_key, encoded, fetched_at),
        )
    return fetched_at


def _blank_priorities(day: str) -> list[dict[str, Any]]:
    return [{"slot": slot, "text": "", "done": False} for slot in (1, 2, 3)]


def get_priorities(day: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT slot, text, done FROM priorities WHERE day = ? ORDER BY slot",
            (day,),
        ).fetchall()
    by_slot = {int(row["slot"]): row for row in rows}
    items: list[dict[str, Any]] = []
    for slot in (1, 2, 3):
        row = by_slot.get(slot)
        if row is None:
            items.append({"slot": slot, "text": "", "done": False})
        else:
            items.append(
                {
                    "slot": slot,
                    "text": str(row["text"]),
                    "done": bool(row["done"]),
                }
            )
    return items


def save_priorities(day: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = time.time()
    cleaned: list[tuple[str, int, str, int, float]] = []
    seen: set[int] = set()
    for item in items:
        slot = int(item["slot"])
        if slot not in (1, 2, 3) or slot in seen:
            raise ValueError("priorities must use slots 1, 2, and 3 once each")
        seen.add(slot)
        text = str(item.get("text") or "").strip()[:200]
        done = 1 if item.get("done") else 0
        cleaned.append((day, slot, text, done, now))
    if seen != {1, 2, 3}:
        raise ValueError("priorities must include slots 1, 2, and 3")
    with connect() as connection:
        connection.executemany(
            """
            INSERT INTO priorities (day, slot, text, done, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(day, slot) DO UPDATE SET
                text = excluded.text,
                done = excluded.done,
                updated_at = excluded.updated_at
            """,
            cleaned,
        )
    return get_priorities(day)


def archive_priorities(day: str) -> dict[str, Any]:
    """Snapshot today's checklist, then clear the active slots."""
    previous = get_priorities(day)
    now = time.time()
    kept = [item for item in previous if item["text"] or item["done"]]
    with connect() as connection:
        if kept:
            connection.executemany(
                """
                INSERT INTO priority_snapshots (day, slot, text, done, archived_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(day, item["slot"], item["text"], 1 if item["done"] else 0, now) for item in kept],
            )
    saved = save_priorities(day, _blank_priorities(day))
    return {"day": day, "archived": previous, "items": saved}


def list_archive(before_day: str, limit: int = 14) -> list[dict[str, Any]]:
    with connect() as connection:
        days = connection.execute(
            """
            SELECT DISTINCT day FROM priorities
            WHERE day < ? AND (text != '' OR done = 1)
            ORDER BY day DESC
            LIMIT ?
            """,
            (before_day, limit),
        ).fetchall()
    archive: list[dict[str, Any]] = []
    for row in days:
        day = str(row["day"])
        archive.append({"day": day, "items": get_priorities(day)})

    with connect() as connection:
        snapshots = connection.execute(
            """
            SELECT day, slot, text, done, archived_at
            FROM priority_snapshots
            WHERE day = ?
            ORDER BY archived_at DESC, slot
            """,
            (before_day,),
        ).fetchall()
    grouped: dict[float, list[dict[str, Any]]] = {}
    for row in snapshots:
        stamp = float(row["archived_at"])
        grouped.setdefault(stamp, []).append(
            {
                "slot": int(row["slot"]),
                "text": str(row["text"]),
                "done": bool(row["done"]),
            }
        )
    for stamp, items in grouped.items():
        archive.insert(
            0,
            {
                "day": before_day + " · cleared",
                "items": items,
            },
        )
    return archive[: limit + 4]
