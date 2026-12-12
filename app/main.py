"""Morning Briefing FastAPI application."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import load_config
from app.db import archive_priorities, get_priorities, init_db, list_archive, save_priorities
from app.services.briefing import build_briefing, today_key

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"

app = FastAPI(title="Morning Briefing", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class FetchSiteMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            site = request.headers.get("sec-fetch-site")
            if site is not None and site not in {"same-origin", "none"}:
                return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)


app.add_middleware(FetchSiteMiddleware)


class PriorityItem(BaseModel):
    slot: int = Field(ge=1, le=3)
    text: str = Field(default="", max_length=200)
    done: bool = False


class PriorityWrite(BaseModel):
    day: str | None = None
    items: list[PriorityItem]


def _parse_day(value: str | None) -> str:
    config = load_config()
    if not value:
        return today_key(config)
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="day must be YYYY-MM-DD") from exc


@app.on_event("startup")
def _startup() -> None:
    init_db()
    load_config()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def public_config() -> dict[str, Any]:
    config = load_config()
    return {
        "location": {
            "name": config.location.name,
            "timezone": config.location.timezone,
        },
        "ttl_seconds": config.ttl_seconds,
        "tickers": [ticker.symbol for ticker in config.tickers],
        "categories": sorted({feed.category for feed in config.feeds}),
        "links": [{"label": link.label, "href": link.href} for link in config.links],
    }


@app.get("/api/briefing")
async def briefing(force: bool = Query(default=False)) -> dict[str, Any]:
    try:
        return await build_briefing(force=force)
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/refresh")
async def refresh() -> dict[str, Any]:
    return await build_briefing(force=True)


@app.get("/api/priorities")
def read_priorities(day: str | None = None) -> dict[str, Any]:
    resolved = _parse_day(day)
    return {
        "day": resolved,
        "items": get_priorities(resolved),
        "archive": list_archive(resolved),
    }


@app.put("/api/priorities")
def write_priorities(body: PriorityWrite) -> dict[str, Any]:
    resolved = _parse_day(body.day)
    try:
        items = save_priorities(resolved, [item.model_dump() for item in body.items])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"day": resolved, "items": items, "archive": list_archive(resolved)}


@app.post("/api/priorities/archive")
def archive_today(day: str | None = None) -> dict[str, Any]:
    resolved = _parse_day(day)
    archived = archive_priorities(resolved)
    archived["archive"] = list_archive(resolved)
    return archived
