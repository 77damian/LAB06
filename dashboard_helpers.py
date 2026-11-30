"""Pure helper functions for the Streamlit sensor dashboard (task H5).

This module has no Streamlit, SQLite, or clock dependencies so every function
can be unit-tested deterministically.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import math
from typing import Any

try:
    from trend_analysis import linear_trend as _external_linear_trend
    from trend_analysis import moving_average as _external_moving_average
except ImportError:
    _external_linear_trend = None
    _external_moving_average = None


RANGE_CHOICES: dict[str, int] = {
    "Last 1 hour": 1,
    "Last 6 hours": 6,
    "Last 24 hours": 24,
}

_BUCKET_SPECS: list[tuple[str, int]] = [
    ("10s", 10),
    ("1m", 60),
    ("5m", 300),
    ("15m", 900),
    ("1h", 3600),
]

_RAW_THRESHOLD_SECONDS = 15 * 60


def _ensure_utc(dt: datetime, name: str = "datetime") -> datetime:
    """Validate that a datetime is timezone-aware and return it in UTC."""
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise ValueError(f"{name} must be a timezone-aware datetime.")
    return dt.astimezone(timezone.utc)


def _validate_finite(value: Any, name: str = "value") -> float:
    """Validate that a number is finite and not a boolean."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _moving_average(values: list[float], samples: int) -> list[float]:
    """Use H4's trend_analysis.moving_average when available, else local fallback."""
    if _external_moving_average is not None:
        return _external_moving_average(values, samples)

    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        raise ValueError("samples must be an integer >= 1.")
    result: list[float] = []
    window_sum = 0.0
    clean_values = [_validate_finite(v, "value") for v in values]
    for idx, val in enumerate(clean_values):
        window_sum += val
        if idx >= samples:
            window_sum -= clean_values[idx - samples]
        count = min(idx + 1, samples)
        result.append(window_sum / count)
    return result


def _linear_trend(points: list[dict[str, Any]]) -> dict[str, Any]:
    """Use H4's trend_analysis.linear_trend when available, else local fallback."""
    if _external_linear_trend is not None:
        return _external_linear_trend(points)

    if not points:
        return {"slope_per_minute": None, "value_at_start": None, "fitted_values": []}

    t0 = _ensure_utc(points[0]["time"], "point['time']")
    xs: list[float] = []
    ys: list[float] = []
    for pt in points:
        dt = _ensure_utc(pt["time"], "point['time']")
        xs.append((dt - t0).total_seconds() / 60.0)
        ys.append(_validate_finite(pt["value"], "point['value']"))

    if len(set(xs)) < 2:
        return {
            "slope_per_minute": None,
            "value_at_start": None,
            "fitted_values": [None] * len(points),
        }

    n = len(xs)
    x_mean = sum(xs) / n
    y_mean = sum(ys) / n
    sxx = sum((x - x_mean) ** 2 for x in xs)
    if sxx == 0.0:
        return {
            "slope_per_minute": None,
            "value_at_start": None,
            "fitted_values": [None] * len(points),
        }
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = y_mean - slope * x_mean
    fitted = [intercept + slope * x for x in xs]
    return {
        "slope_per_minute": slope,
        "value_at_start": intercept,
        "fitted_values": fitted,
    }


def round_down_to_interval(dt: datetime, interval_seconds: float) -> datetime:
    """Round a UTC datetime down to an interval boundary for stable cache keys."""
    utc_dt = _ensure_utc(dt, "dt")
    interval = _validate_finite(interval_seconds, "interval_seconds")
    if interval <= 0:
        raise ValueError("interval_seconds must be positive.")
    epoch_seconds = utc_dt.timestamp()
    floored = math.floor(epoch_seconds / interval) * interval
    return datetime.fromtimestamp(floored, tz=timezone.utc)


def range_for_choice(choice: str, now: datetime) -> tuple[datetime, datetime]:
    """Return (start, end) in UTC for one of RANGE_CHOICES."""
    if choice not in RANGE_CHOICES:
        raise ValueError(f"Unknown range choice: {choice!r}")
    end = _ensure_utc(now, "now")
    start = end - timedelta(hours=RANGE_CHOICES[choice])
    return start, end


def choose_bucket(start: datetime, end: datetime, max_points: int = 1000) -> str:
    """Pick the smallest bucket that yields at most max_points buckets in [start, end)."""
    start_utc = _ensure_utc(start, "start")
    end_utc = _ensure_utc(end, "end")
    if start_utc >= end_utc:
        raise ValueError("start must be strictly before end.")
    if isinstance(max_points, bool) or not isinstance(max_points, int) or max_points < 1:
        raise ValueError("max_points must be an integer >= 1.")

    duration_seconds = (end_utc - start_utc).total_seconds()
    if duration_seconds <= _RAW_THRESHOLD_SECONDS:
        return "raw"

    for name, bucket_seconds in _BUCKET_SPECS:
        estimated_points = math.ceil(duration_seconds / bucket_seconds)
        if estimated_points <= max_points:
            return name
    return "1h"


def format_number(value: float | None, digits: int = 2, unit: str = "") -> str:
    """Format a numeric value with precision and optional unit; None becomes '—'."""
    if isinstance(digits, bool) or not isinstance(digits, int) or digits < 0:
        raise ValueError("digits must be a non-negative integer.")
    if value is None:
        return "—"
    number = _validate_finite(value, "value")
    text = f"{number:.{digits}f}"
    return f"{text} {unit}" if unit else text


def build_chart_columns(
    points: list[dict[str, Any]],
    moving_average_samples: int | None,
    show_trend: bool,
) -> dict[str, list[Any]]:
    """Build equal-length columns for st.line_chart from Store points."""
    if moving_average_samples is not None:
        if (
            isinstance(moving_average_samples, bool)
            or not isinstance(moving_average_samples, int)
            or moving_average_samples < 1
        ):
            raise ValueError("moving_average_samples must be an integer >= 1 or None.")

    columns: dict[str, list[Any]] = {
        "Time (UTC)": [],
        "Measurement": [],
    }
    if moving_average_samples is not None:
        columns["Moving average"] = []
    if show_trend:
        columns["Linear trend"] = []

    if not points:
        return columns

    times = [_ensure_utc(pt["time"], "point['time']") for pt in points]
    values = [_validate_finite(pt["value"], "point['value']") for pt in points]

    columns["Time (UTC)"] = times
    columns["Measurement"] = values

    if moving_average_samples is not None:
        columns["Moving average"] = _moving_average(values, moving_average_samples)

    if show_trend:
        trend = _linear_trend([{"time": t, "value": v} for t, v in zip(times, values)])
        columns["Linear trend"] = trend["fitted_values"]

    return columns


def points_to_csv(series: dict[str, str], unit: str, points: list[dict[str, Any]]) -> str:
    """Serialise points for a single series into CSV with ISO 8601 UTC timestamps."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["time", "room", "sensor_id", "metric", "unit", "value"])
    room = series["room"]
    sensor_id = series["sensor_id"]
    metric = series["metric"]
    for pt in points:
        dt = _ensure_utc(pt["time"], "point['time']")
        val = _validate_finite(pt["value"], "point['value']")
        writer.writerow([dt.isoformat(), room, sensor_id, metric, unit, val])
    return buffer.getvalue()


def freshness(
    health: dict[str, Any],
    now: datetime,
    stale_after_seconds: float = 30.0,
) -> tuple[str, str]:
    """Return (level, message) describing collector/database freshness."""
    now_utc = _ensure_utc(now, "now")
    stale_limit = _validate_finite(stale_after_seconds, "stale_after_seconds")
    if stale_limit <= 0:
        raise ValueError("stale_after_seconds must be positive.")

    db_status = health.get("database", "ok")
    if db_status != "ok":
        return ("error", f"Database status: {db_status}.")

    total_readings = health.get("total_readings", 0)
    last_time = health.get("last_reading_time")
    if not total_readings or last_time is None:
        return ("info", "Waiting for the first reading.")

    last_utc = _ensure_utc(last_time, "health['last_reading_time']")
    age = (now_utc - last_utc).total_seconds()

    if age < -2.0:
        return ("warning", "Timestamp is in the future. Check the clocks.")
    if age <= stale_limit:
        display_age = max(0.0, age)
        return ("success", f"Recent reading: {display_age:.1f} s old.")
    return (
        "warning",
        f"Stale data: no reading for {round(age)} s. Is the collector running?",
    )


def apply_store_fetch(
    state: dict[str, Any],
    key: str,
    fetcher: Any,
) -> tuple[Any, str | None, str | None]:
    """Execute a store call and keep the last good result in state on StoreError.

    Returns (value, warning_message, info_message).
    """
    try:
        result = fetcher()
    except Exception as exc:
        mro_names = {base.__name__ for base in type(exc).__mro__}
        if "SeriesNotFound" in mro_names:
            return None, None, "No data for this series."
        if "StoreError" in mro_names:
            warning = f"Database read error (showing last good view if available): {exc}"
            return state.get(key), warning, None
        raise

    state[key] = result
    return result, None, None


def load_series_view(
    store_mod: Any,
    conn: Any,
    series: dict[str, str],
    start: datetime,
    end: datetime,
    scale: float,
    offset: float,
    expected_interval_seconds: float,
    state: dict[str, Any],
    max_points: int = 1000,
) -> dict[str, Any]:
    """Fetch latest, summary, readings, and quality while keeping last good view on StoreError."""
    bucket = choose_bucket(start, end, max_points=max_points)
    series_key = (series["room"], series["sensor_id"], series["metric"])
    cache_key = f"view:{series_key[0]}:{series_key[1]}:{series_key[2]}"

    warnings: list[str] = []
    infos: list[str] = []

    def _fetch_all() -> dict[str, Any]:
        latest = store_mod.get_latest(conn, series, scale=scale, offset=offset)
        summary = store_mod.get_summary(conn, series, start, end, scale=scale, offset=offset)
        readings = store_mod.get_readings(
            conn,
            series,
            start,
            end,
            bucket=bucket,
            scale=scale,
            offset=offset,
        )
        quality = store_mod.get_quality(
            conn,
            series,
            start,
            end,
            expected_interval_seconds=expected_interval_seconds,
        )
        return {
            "bucket": bucket,
            "latest": latest,
            "summary": summary,
            "readings": readings,
            "quality": quality,
        }

    view, warn, info = apply_store_fetch(state, cache_key, _fetch_all)
    if warn:
        warnings.append(warn)
    if info:
        infos.append(info)

    return {
        "view": view,
        "bucket": view["bucket"] if view else bucket,
        "warnings": warnings,
        "infos": infos,
    }
