"""In-memory mock implementation of the store.py contract (task H5, section 5.5b).

Provides deterministic simulated sensor history for two series
(laboratory/station-01/temperature and laboratory/station-01/humidity) with a
deliberate 10-minute gap, reusing analysis.extended_summary and trend_analysis
when available. Switchable in dashboard.py via STORE_BACKEND=mock.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
import math
import random
from statistics import fmean
from typing import Any

from analysis import extended_summary

try:
    from trend_analysis import linear_trend
except ImportError:
    from dashboard_helpers import _linear_trend as linear_trend


class StoreError(Exception):
    """Base error for store backends."""


class SeriesNotFound(StoreError):
    """Raised when the requested series has no rows."""


class InvalidQuery(StoreError):
    """Raised when query parameters are invalid or exceed limits."""


class DatabaseUnavailable(StoreError):
    """Raised when the backing store cannot be accessed."""


BUCKETS: dict[str, int | None] = {
    "raw": None,
    "10s": 10,
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}

_INTERVAL_SECONDS = 5
_INTERVAL_MS = _INTERVAL_SECONDS * 1000
_GAP_DURATION = timedelta(minutes=10)

_SERIES_DEFS: dict[tuple[str, str, str], dict[str, Any]] = {
    ("laboratory", "station-01", "temperature"): {
        "unit": "C",
        "seed": 101,
    },
    ("laboratory", "station-01", "humidity"): {
        "unit": "%",
        "seed": 202,
    },
}


def _align_5s(dt: datetime) -> datetime:
    """Floor a UTC datetime to a 5-second boundary."""
    epoch_s = int(dt.timestamp())
    aligned = (epoch_s // _INTERVAL_SECONDS) * _INTERVAL_SECONDS
    return datetime.fromtimestamp(aligned, tz=timezone.utc)


_INITIAL_END = _align_5s(datetime.now(timezone.utc) - timedelta(seconds=3))
_START_TIME = _INITIAL_END - timedelta(hours=24)
_GAP_START = _INITIAL_END - timedelta(hours=2, minutes=10)
_GAP_END = _GAP_START + _GAP_DURATION


def _ensure_utc(dt: Any, name: str) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise InvalidQuery(f"{name} must be a timezone-aware datetime.")
    return dt.astimezone(timezone.utc)


def _validate_series(series: Any) -> tuple[str, str, str]:
    if not isinstance(series, dict):
        raise SeriesNotFound("Series must be a dict.")
    try:
        key = (series["room"], series["sensor_id"], series["metric"])
    except KeyError as exc:
        raise SeriesNotFound(f"Incomplete series identity: {exc}") from exc
    if key not in _SERIES_DEFS:
        raise SeriesNotFound(f"Unknown series: {key!r}")
    return key


def _validate_calibration(scale: Any, offset: Any) -> tuple[float, float]:
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale):
        raise InvalidQuery("scale must be a finite positive number.")
    if scale <= 0:
        raise InvalidQuery("scale must be greater than 0.")
    if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset):
        raise InvalidQuery("offset must be a finite number.")
    return float(scale), float(offset)


def _validate_range(start: Any, end: Any) -> tuple[datetime, datetime]:
    start_utc = _ensure_utc(start, "start")
    end_utc = _ensure_utc(end, "end")
    if start_utc >= end_utc:
        raise InvalidQuery("start must be strictly before end.")
    return start_utc, end_utc


def _point_value(key: tuple[str, str, str], dt: datetime) -> float:
    """Deterministic realistic value for a series at a given UTC timestamp."""
    spec = _SERIES_DEFS[key]
    ts_s = int(dt.timestamp())
    rng = random.Random(f"{spec['seed']}:{ts_s}")
    hour_of_day = dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    daily_wave = math.sin(2.0 * math.pi * (hour_of_day - 9.0) / 24.0)

    if key[2] == "temperature":
        return 21.0 + 2.0 * daily_wave + rng.gauss(0.0, 0.08)

    # Humidity moves opposite to temperature and stays in [0, 100].
    raw_h = 50.0 - 4.0 * daily_wave + rng.gauss(0.0, 0.35)
    return max(0.0, min(100.0, raw_h))


def _current_end(now: datetime | None = None) -> datetime:
    ref = datetime.now(timezone.utc) if now is None else _ensure_utc(now, "now")
    candidate = _align_5s(ref - timedelta(seconds=3))
    return max(_INITIAL_END, candidate)


@lru_cache(maxsize=8)
def _generate_raw_series(key: tuple[str, str, str], end_limit: datetime) -> tuple[tuple[datetime, float], ...]:
    """Generate deterministic raw (time, value_raw) pairs from _START_TIME through end_limit."""
    points: list[tuple[datetime, float]] = []
    start_s = int(_START_TIME.timestamp())
    end_s = int(end_limit.timestamp())
    gap_start_s = int(_GAP_START.timestamp())
    gap_end_s = int(_GAP_END.timestamp())

    for ts_s in range(start_s, end_s + 1, _INTERVAL_SECONDS):
        if gap_start_s <= ts_s < gap_end_s:
            continue
        dt = datetime.fromtimestamp(ts_s, tz=timezone.utc)
        points.append((dt, _point_value(key, dt)))
    return tuple(points)


def list_series(conn: Any) -> list[dict[str, Any]]:
    """Return metadata for all available series sorted by (room, sensor_id, metric)."""
    end_limit = _current_end()
    result: list[dict[str, Any]] = []
    for key in sorted(_SERIES_DEFS):
        raw = _generate_raw_series(key, end_limit)
        room, sensor_id, metric = key
        result.append(
            {
                "room": room,
                "sensor_id": sensor_id,
                "metric": metric,
                "unit": _SERIES_DEFS[key]["unit"],
                "count": len(raw),
                "first_time": raw[0][0],
                "last_time": raw[-1][0],
            }
        )
    return result


def get_latest(
    conn: Any,
    series: dict[str, str],
    scale: float = 1.0,
    offset: float = 0.0,
) -> dict[str, Any] | None:
    """Return the most recent calibrated point for a series."""
    key = _validate_series(series)
    s_val, o_val = _validate_calibration(scale, offset)
    end_limit = _current_end()
    raw = _generate_raw_series(key, end_limit)
    if not raw:
        return None
    last_dt, last_raw = raw[-1]
    return {"time": last_dt, "value": last_raw * s_val + o_val}


def get_readings(
    conn: Any,
    series: dict[str, str],
    start: datetime,
    end: datetime,
    bucket: str = "raw",
    scale: float = 1.0,
    offset: float = 0.0,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    """Return raw or bucketed points in [start, end) ascending by time."""
    key = _validate_series(series)
    start_utc, end_utc = _validate_range(start, end)
    s_val, o_val = _validate_calibration(scale, offset)

    if bucket not in BUCKETS:
        raise InvalidQuery(f"Unknown bucket: {bucket!r}")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise InvalidQuery("limit must be a positive integer.")

    raw = _generate_raw_series(key, _current_end())
    in_range = [(dt, val) for dt, val in raw if start_utc <= dt < end_utc]

    bucket_seconds = BUCKETS[bucket]
    if bucket_seconds is None:
        if len(in_range) > limit:
            raise InvalidQuery(f"Result count {len(in_range)} exceeds limit {limit}.")
        return [
            {"time": dt, "value": val * s_val + o_val}
            for dt, val in in_range
        ]

    bucket_ms = bucket_seconds * 1000
    grouped: dict[int, list[float]] = {}
    for dt, val in in_range:
        ts_ms = int(dt.timestamp() * 1000)
        bucket_start_ms = (ts_ms // bucket_ms) * bucket_ms
        grouped.setdefault(bucket_start_ms, []).append(val * s_val + o_val)

    if len(grouped) > limit:
        raise InvalidQuery(f"Bucket count {len(grouped)} exceeds limit {limit}.")

    points: list[dict[str, Any]] = []
    for bucket_start_ms in sorted(grouped):
        vals = grouped[bucket_start_ms]
        points.append(
            {
                "time": datetime.fromtimestamp(bucket_start_ms / 1000.0, tz=timezone.utc),
                "value": fmean(vals),
                "min": min(vals),
                "max": max(vals),
                "count": len(vals),
            }
        )
    return points


def get_summary(
    conn: Any,
    series: dict[str, str],
    start: datetime,
    end: datetime,
    scale: float = 1.0,
    offset: float = 0.0,
) -> dict[str, Any]:
    """Return summary statistics and linear trend slope over raw readings in [start, end)."""
    key = _validate_series(series)
    start_utc, end_utc = _validate_range(start, end)
    s_val, o_val = _validate_calibration(scale, offset)

    raw = _generate_raw_series(key, _current_end())
    calibrated_points = [
        {"time": dt, "value": val * s_val + o_val}
        for dt, val in raw
        if start_utc <= dt < end_utc
    ]
    values = [pt["value"] for pt in calibrated_points]
    summary = extended_summary(values)
    trend = linear_trend(calibrated_points)
    summary["slope_per_minute"] = trend["slope_per_minute"]
    return summary


def get_quality(
    conn: Any,
    series: dict[str, str],
    start: datetime,
    end: datetime,
    expected_interval_seconds: float,
) -> dict[str, Any]:
    """Return completeness, gaps, and duplicate counts for [start, end)."""
    key = _validate_series(series)
    start_utc, end_utc = _validate_range(start, end)

    if (
        isinstance(expected_interval_seconds, bool)
        or not isinstance(expected_interval_seconds, (int, float))
        or not math.isfinite(expected_interval_seconds)
        or expected_interval_seconds <= 0
    ):
        raise InvalidQuery("expected_interval_seconds must be a positive finite number.")

    interval = float(expected_interval_seconds)
    raw = _generate_raw_series(key, _current_end())
    in_range = [dt for dt, _ in raw if start_utc <= dt < end_utc]

    expected_count = math.floor((end_utc - start_utc).total_seconds() / interval)
    actual_count = len(in_range)
    coverage = (actual_count / expected_count) if expected_count > 0 else None

    gaps: list[dict[str, Any]] = []
    duplicates = 0
    prev_dt: datetime | None = None
    prev_ms: int | None = None

    for dt in in_range:
        ts_ms = int(dt.timestamp() * 1000)
        if prev_dt is not None and prev_ms is not None:
            if ts_ms == prev_ms:
                duplicates += 1
            pause = (dt - prev_dt).total_seconds()
            if pause > 3.0 * interval:
                gaps.append(
                    {
                        "from": prev_dt,
                        "to": dt,
                        "missing_approx": max(1, round(pause / interval) - 1),
                    }
                )
        prev_dt = dt
        prev_ms = ts_ms

    return {
        "expected_count": expected_count,
        "actual_count": actual_count,
        "coverage": coverage,
        "gaps": gaps,
        "duplicates": duplicates,
    }


def get_health(conn: Any, now: datetime | None = None) -> dict[str, Any]:
    """Return overall mock database health and age of the latest reading."""
    now_utc = datetime.now(timezone.utc) if now is None else _ensure_utc(now, "now")
    # Do not jump ahead of an explicitly injected test clock.
    end_limit = _INITIAL_END if now is not None else _current_end()

    total_readings = 0
    last_time: datetime | None = None
    for key in _SERIES_DEFS:
        raw = _generate_raw_series(key, end_limit)
        total_readings += len(raw)
        if raw and (last_time is None or raw[-1][0] > last_time):
            last_time = raw[-1][0]

    age = (now_utc - last_time).total_seconds() if last_time is not None else None
    return {
        "database": "ok",
        "total_readings": total_readings,
        "last_reading_time": last_time,
        "last_reading_age_seconds": age,
    }
