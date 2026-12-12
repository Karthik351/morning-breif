"""Open-Meteo current conditions and the next 24 hours."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from app.config import AppConfig

WMO_LABELS: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Dense drizzle",
    56: "Freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with heavy hail",
}


def weather_label(code: int | None) -> str:
    if code is None:
        return "Unknown"
    return WMO_LABELS.get(int(code), f"Code {code}")


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def fetch_weather(client: httpx.AsyncClient, config: AppConfig) -> dict[str, Any]:
    location = config.location
    params = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "current": ",".join(
            [
                "temperature_2m",
                "relative_humidity_2m",
                "apparent_temperature",
                "precipitation",
                "weather_code",
                "wind_speed_10m",
                "wind_direction_10m",
                "is_day",
            ]
        ),
        "hourly": ",".join(
            [
                "temperature_2m",
                "precipitation_probability",
                "weather_code",
                "wind_speed_10m",
            ]
        ),
        "forecast_days": 2,
        "timezone": location.timezone,
        "wind_speed_unit": "kmh",
    }
    response = await client.get("https://api.open-meteo.com/v1/forecast", params=params)
    response.raise_for_status()
    payload = response.json()
    current = payload.get("current") or {}
    hourly = payload.get("hourly") or {}
    times: list[str] = list(hourly.get("time") or [])
    current_time = str(current.get("time") or "")
    start = 0
    if current_time and current_time in times:
        start = times.index(current_time)
    elif current_time:
        for index, stamp in enumerate(times):
            if stamp >= current_time[:13]:
                start = index
                break

    hours: list[dict[str, Any]] = []
    for index in range(start, min(start + 24, len(times))):
        code = _as_int((hourly.get("weather_code") or [None])[index] if index < len(hourly.get("weather_code") or []) else None)
        hours.append(
            {
                "time": times[index],
                "temperature": _as_float(_nth(hourly.get("temperature_2m"), index)),
                "precipitation_probability": _as_int(_nth(hourly.get("precipitation_probability"), index)),
                "weather_code": code,
                "label": weather_label(code),
                "wind_speed": _as_float(_nth(hourly.get("wind_speed_10m"), index)),
            }
        )

    code = _as_int(current.get("weather_code"))
    observed = current_time
    try:
        observed_label = datetime.fromisoformat(current_time).strftime("%H:%M")
    except ValueError:
        observed_label = current_time

    return {
        "location": location.name,
        "timezone": payload.get("timezone") or location.timezone,
        "observed_at": observed,
        "observed_label": observed_label,
        "temperature": _as_float(current.get("temperature_2m")),
        "feels_like": _as_float(current.get("apparent_temperature")),
        "humidity": _as_int(current.get("relative_humidity_2m")),
        "precipitation": _as_float(current.get("precipitation")),
        "wind_speed": _as_float(current.get("wind_speed_10m")),
        "wind_direction": _as_int(current.get("wind_direction_10m")),
        "is_day": bool(current.get("is_day")),
        "weather_code": code,
        "label": weather_label(code),
        "units": {
            "temperature": (payload.get("current_units") or {}).get("temperature_2m", "°C"),
            "wind": (payload.get("current_units") or {}).get("wind_speed_10m", "km/h"),
        },
        "hours": hours,
    }


def _nth(values: Any, index: int) -> Any:
    if not isinstance(values, list) or index >= len(values):
        return None
    return values[index]
