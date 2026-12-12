# Morning Briefing

A local-first morning dashboard. It reads weather, market quotes, and RSS feeds, and keeps today's top three priorities in a SQLite file on this machine. No API keys and no cloud database.

## What it shows

- Current weather and the next 24 hours from Open-Meteo, using the coordinates in `config.yaml`
- Daily price and percent change for the tickers in `config.yaml`, from Yahoo Finance public chart data, with `yfinance` as a fallback
- News from the RSS and Atom feeds in `config.yaml`, deduplicated, newest first, filterable by category
- A "Top 3 priorities" checklist stored in `briefing.db` and grouped by local date
- A SQLite cache so reloads stay fast until the TTL expires (30 minutes by default)

If one feed or quote fails, that widget shows an error badge and the rest of the page still loads. **Force refresh** in the header bypasses the cache.

## Run locally

Python 3.12 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8741
```

Open [http://127.0.0.1:8741](http://127.0.0.1:8741).

## Configuration

All user settings live in `config.yaml` at the project root:

- `location`: place name, latitude, longitude, and IANA timezone
- `cache.ttl_seconds`: freshness window for weather, quotes, and feeds
- `tickers`: Yahoo symbols such as `AAPL`, `SPY`, and `BTC-USD`
- `feeds`: RSS or Atom URLs with a display name and category
- `links`: quick links shown on the dashboard

The server rereads `config.yaml` when the file changes. Restart is not required.

## Data on disk

- `briefing.db` is created on first start. It holds the response cache and the priority checklist.
- Cache rows expire by TTL. Older priority days stay in the archive until you clear them from the page.
- Nothing is sent to a paid API. The browser loads Tailwind CSS and Alpine.js from their public CDNs.

## API

- `GET /api/briefing` returns the full dashboard payload. Add `?force=true` to skip the cache.
- `POST /api/refresh` is the same as a forced briefing fetch.
- `GET /api/priorities` and `PUT /api/priorities` read and save today's checklist.
- `POST /api/priorities/archive` clears today's checklist and leaves earlier days in the archive.
