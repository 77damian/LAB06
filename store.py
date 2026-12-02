import sqlite3
from datetime import datetime, timezone
from analysis import extended_summary
from trend_analysis import linear_trend


class StoreError(Exception):
    pass


class SeriesNotFound(StoreError):
    pass


class InvalidQuery(StoreError):
    pass


class DatabaseUnavailable(StoreError):
    pass


BUCKETS = {"raw": None, "10s": 10, "1m": 60, "5m": 300, "15m": 900, "1h": 3600}


def _to_ms(dt):
    if not isinstance(dt, datetime) or dt.tzinfo is None:
        raise InvalidQuery("Time must be timezone-aware datetime")
    return int(dt.timestamp() * 1000)


def _from_ms(ms):
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _query(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error as e:
        raise DatabaseUnavailable(str(e))


def _check_series(series):
    if not isinstance(series, dict) or "room" not in series or "sensor_id" not in series or "metric" not in series:
        raise InvalidQuery("Invalid series")
    return series["room"], series["sensor_id"], series["metric"]


def _check_window(conn, series, start, end):
    room, sensor_id, metric = _check_series(series)
    start_ms = _to_ms(start)
    end_ms = _to_ms(end)
    if start_ms >= end_ms:
        raise InvalidQuery("start must be before end")

    found = _query(
        conn,
        "SELECT 1 FROM readings WHERE room=? AND sensor_id=? AND metric=? LIMIT 1",
        (room, sensor_id, metric),
    )
    if not found:
        raise SeriesNotFound(f"Series not found: {room}/{sensor_id}/{metric}")

    return room, sensor_id, metric, start_ms, end_ms


def list_series(conn):
    rows = _query(
        conn,
        "SELECT room, sensor_id, metric, MIN(unit), COUNT(*), MIN(ts_ms), MAX(ts_ms) "
        "FROM readings GROUP BY room, sensor_id, metric ORDER BY room, sensor_id, metric",
    )
    result = []
    for r in rows:
        result.append({
            "room": r[0],
            "sensor_id": r[1],
            "metric": r[2],
            "unit": r[3],
            "count": r[4],
            "first_time": _from_ms(r[5]),
            "last_time": _from_ms(r[6]),
        })
    return result


def get_latest(conn, series, scale=1.0, offset=0.0):
    if scale <= 0:
        raise InvalidQuery("scale must be > 0")
    room, sensor_id, metric = _check_series(series)

    rows = _query(
        conn,
        "SELECT ts_ms, value_raw FROM readings WHERE room=? AND sensor_id=? AND metric=? "
        "ORDER BY ts_ms DESC, id DESC LIMIT 1",
        (room, sensor_id, metric),
    )
    if not rows:
        return None
    return {"time": _from_ms(rows[0][0]), "value": rows[0][1] * scale + offset}


def get_readings(conn, series, start, end, bucket="raw", scale=1.0, offset=0.0, limit=5000):
    if bucket not in BUCKETS:
        raise InvalidQuery("Unknown bucket")
    if scale <= 0:
        raise InvalidQuery("scale must be > 0")
    if limit < 1:
        raise InvalidQuery("limit must be >= 1")

    room, sensor_id, metric, start_ms, end_ms = _check_window(conn, series, start, end)
    sec = BUCKETS[bucket]

    if sec is None:
        rows = _query(
            conn,
            "SELECT ts_ms, value_raw FROM readings "
            "WHERE room=? AND sensor_id=? AND metric=? AND ts_ms >= ? AND ts_ms < ? "
            "ORDER BY ts_ms ASC, id ASC",
            (room, sensor_id, metric, start_ms, end_ms),
        )
        if len(rows) > limit:
            raise InvalidQuery("Too many points")
        return [{"time": _from_ms(r[0]), "value": r[1] * scale + offset} for r in rows]

    b_ms = sec * 1000
    rows = _query(
        conn,
        "SELECT (ts_ms / ?) * ? AS b, AVG(value_raw), MIN(value_raw), MAX(value_raw), COUNT(*) "
        "FROM readings WHERE room=? AND sensor_id=? AND metric=? AND ts_ms >= ? AND ts_ms < ? "
        "GROUP BY b ORDER BY b ASC",
        (b_ms, b_ms, room, sensor_id, metric, start_ms, end_ms),
    )
    if len(rows) > limit:
        raise InvalidQuery("Too many points")

    result = []
    for r in rows:
        result.append({
            "time": _from_ms(r[0]),
            "value": r[1] * scale + offset,
            "min": r[2] * scale + offset,
            "max": r[3] * scale + offset,
            "count": r[4],
        })
    return result


def get_summary(conn, series, start, end, scale=1.0, offset=0.0):
    if scale <= 0:
        raise InvalidQuery("scale must be > 0")

    room, sensor_id, metric, start_ms, end_ms = _check_window(conn, series, start, end)
    rows = _query(
        conn,
        "SELECT ts_ms, value_raw FROM readings "
        "WHERE room=? AND sensor_id=? AND metric=? AND ts_ms >= ? AND ts_ms < ? "
        "ORDER BY ts_ms ASC, id ASC",
        (room, sensor_id, metric, start_ms, end_ms),
    )

    points = [{"time": _from_ms(r[0]), "value": r[1] * scale + offset} for r in rows]
    summary = extended_summary([p["value"] for p in points])
    summary["slope_per_minute"] = linear_trend(points)["slope_per_minute"]
    return summary


def get_quality(conn, series, start, end, expected_interval_seconds):
    if expected_interval_seconds <= 0:
        raise InvalidQuery("expected_interval_seconds must be > 0")

    room, sensor_id, metric, start_ms, end_ms = _check_window(conn, series, start, end)
    rows = _query(
        conn,
        "SELECT ts_ms FROM readings "
        "WHERE room=? AND sensor_id=? AND metric=? AND ts_ms >= ? AND ts_ms < ? "
        "ORDER BY ts_ms ASC, id ASC",
        (room, sensor_id, metric, start_ms, end_ms),
    )

    actual = len(rows)
    expected = int((end - start).total_seconds() // expected_interval_seconds)
    gaps = []
    duplicates = 0

    for i in range(1, actual):
        prev_ms = rows[i - 1][0]
        curr_ms = rows[i][0]
        if curr_ms == prev_ms:
            duplicates += 1
        pause = (curr_ms - prev_ms) / 1000.0
        if pause > 3 * expected_interval_seconds:
            gaps.append({
                "from": _from_ms(prev_ms),
                "to": _from_ms(curr_ms),
                "missing_approx": round(pause / expected_interval_seconds) - 1,
            })

    coverage = actual / expected if expected > 0 else None
    return {
        "expected_count": expected,
        "actual_count": actual,
        "coverage": coverage,
        "gaps": gaps,
        "duplicates": duplicates,
    }


def get_health(conn, now=None):
    if now is None:
        now = datetime.now(timezone.utc)
    else:
        _to_ms(now)

    row = _query(conn, "SELECT COUNT(*), MAX(ts_ms) FROM readings")[0]
    if row[0] == 0 or row[1] is None:
        return {
            "database": "ok",
            "total_readings": 0,
            "last_reading_time": None,
            "last_reading_age_seconds": None,
        }

    last_dt = _from_ms(row[1])
    return {
        "database": "ok",
        "total_readings": row[0],
        "last_reading_time": last_dt,
        "last_reading_age_seconds": (now - last_dt).total_seconds(),
    }