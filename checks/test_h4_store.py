import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import store
from seed_demo_db import SCHEMA, seed_demo_db
from trend_analysis import extended_summary, linear_trend, moving_average

SERIES = {"room": "laboratory", "sensor_id": "station-01", "metric": "temperature"}
T0 = datetime(2026, 11, 21, 14, 0, tzinfo=timezone.utc)


def make_db(rows=()):
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    if rows:
        conn.executemany(
            "INSERT INTO readings (time, ts_ms, room, sensor_id, metric, unit, value_raw) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
    return conn


def row(dt, val, metric="temperature", unit="C", room="laboratory", sensor_id="station-01"):
    return (dt.isoformat(), int(dt.timestamp() * 1000), room, sensor_id, metric, unit, val)


class TestH4TrendAnalysis(unittest.TestCase):
    def test_H4_moving_average(self):
        self.assertEqual(moving_average([10, 20, 30, 40], 3), [10.0, 15.0, 20.0, 30.0])
        self.assertEqual(moving_average([], 3), [])
        with self.assertRaises(ValueError):
            moving_average([1, 2], 0)
        with self.assertRaises(ValueError):
            moving_average([1, float("nan")], 2)

    def test_H4_linear_trend_and_summary(self):
        pts = [
            {"time": T0, "value": 20.0},
            {"time": T0 + timedelta(minutes=2), "value": 24.0},
            {"time": T0 + timedelta(minutes=4), "value": 28.0},
        ]
        tr = linear_trend(pts)
        self.assertAlmostEqual(tr["slope_per_minute"], 2.0)
        self.assertAlmostEqual(tr["value_at_start"], 20.0)
        self.assertEqual(len(tr["fitted_values"]), 3)

        one = linear_trend([pts[0]])
        self.assertIsNone(one["slope_per_minute"])
        self.assertEqual(one["fitted_values"], [None])

        empty_sum = extended_summary([])
        self.assertEqual(empty_sum["count"], 0)
        self.assertIsNone(empty_sum["mean"])

        single_sum = extended_summary([5.0])
        self.assertEqual(single_sum["count"], 1)
        self.assertIsNone(single_sum["sample_sd"])


class TestH4Store(unittest.TestCase):
    def test_H4_empty_db_and_unknown_series(self):
        conn = make_db()
        self.assertEqual(store.list_series(conn), [])
        self.assertIsNone(store.get_latest(conn, SERIES))

        health = store.get_health(conn, now=T0)
        self.assertEqual(health["database"], "ok")
        self.assertEqual(health["total_readings"], 0)
        self.assertIsNone(health["last_reading_time"])

        with self.assertRaises(store.SeriesNotFound):
            store.get_readings(conn, SERIES, T0, T0 + timedelta(minutes=5))

    def test_H4_range_calibration_and_buckets(self):
        rows = [
            row(T0, 10.0),
            row(T0 + timedelta(seconds=30), 20.0),
            row(T0 + timedelta(minutes=1), 30.0),
            row(T0 + timedelta(minutes=3), 40.0),  # luka w 2. minucie
        ]
        conn = make_db(rows)

        series_list = store.list_series(conn)
        self.assertEqual(len(series_list), 1)
        self.assertEqual(series_list[0]["count"], 4)

        latest = store.get_latest(conn, SERIES, scale=2.0, offset=1.0)
        self.assertEqual(latest["value"], 81.0)

        # przedział półotwarty [T0, T0 + 1m) nie obejmuje odczytu z 14:01
        raw = store.get_readings(conn, SERIES, T0, T0 + timedelta(minutes=1), scale=2.0, offset=1.0)
        self.assertEqual([p["value"] for p in raw], [21.0, 41.0])

        # kubełki 1m: pusta 2. minuta jest pomijana
        bucketed = store.get_readings(conn, SERIES, T0, T0 + timedelta(minutes=4), bucket="1m")
        self.assertEqual(len(bucketed), 3)
        self.assertEqual(bucketed[0]["value"], 15.0)
        self.assertEqual(bucketed[0]["min"], 10.0)
        self.assertEqual(bucketed[0]["max"], 20.0)
        self.assertEqual(bucketed[0]["count"], 2)

        with self.assertRaises(store.InvalidQuery):
            store.get_readings(conn, SERIES, T0, T0 + timedelta(minutes=4), limit=2)

    def test_H4_summary_and_quality_gaps(self):
        rows = [
            row(T0, 20.0),
            row(T0 + timedelta(seconds=10), 22.0),
            row(T0 + timedelta(seconds=10), 22.0),  # duplikat
            row(T0 + timedelta(seconds=60), 24.0),  # luka 50s przy interwale 10s (> 30s)
        ]
        conn = make_db(rows)

        summary = store.get_summary(conn, SERIES, T0, T0 + timedelta(minutes=2))
        self.assertEqual(summary["count"], 4)
        self.assertEqual(summary["minimum"], 20.0)
        self.assertEqual(summary["maximum"], 24.0)
        self.assertIsNotNone(summary["slope_per_minute"])

        q = store.get_quality(conn, SERIES, T0, T0 + timedelta(seconds=70), expected_interval_seconds=10.0)
        self.assertEqual(q["expected_count"], 7)
        self.assertEqual(q["actual_count"], 4)
        self.assertEqual(q["duplicates"], 1)
        self.assertEqual(len(q["gaps"]), 1)
        self.assertEqual(q["gaps"][0]["missing_approx"], 4)

    def test_H4_invalid_queries(self):
        conn = make_db([row(T0, 20.0)])
        naive = datetime(2026, 11, 21, 14, 0)

        with self.assertRaises(store.InvalidQuery):
            store.get_readings(conn, SERIES, naive, T0 + timedelta(minutes=1))
        with self.assertRaises(store.InvalidQuery):
            store.get_readings(conn, SERIES, T0, T0)
        with self.assertRaises(store.InvalidQuery):
            store.get_readings(conn, SERIES, T0, T0 + timedelta(minutes=1), bucket="99m")
        with self.assertRaises(store.InvalidQuery):
            store.get_latest(conn, SERIES, scale=0)
        with self.assertRaises(store.InvalidQuery):
            store.get_quality(conn, SERIES, T0, T0 + timedelta(minutes=1), expected_interval_seconds=0)


class TestH4SeedAndContract(unittest.TestCase):
    def test_H4_seed_demo_db_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "a.db")
            p2 = os.path.join(tmp, "b.db")
            seed_demo_db(p1, hours=1, interval_seconds=10.0, end=T0, seed=7)
            seed_demo_db(p2, hours=1, interval_seconds=10.0, end=T0, seed=7)

            c1 = sqlite3.connect(p1)
            c2 = sqlite3.connect(p2)
            try:
                r1 = c1.execute("SELECT time, ts_ms, room, sensor_id, metric, value_raw FROM readings").fetchall()
                r2 = c2.execute("SELECT time, ts_ms, room, sensor_id, metric, value_raw FROM readings").fetchall()
                self.assertEqual(r1, r2)

                q = store.get_quality(c1, SERIES, T0 - timedelta(hours=1), T0, expected_interval_seconds=10.0)
                self.assertEqual(len(q["gaps"]), 1)
            finally:
                c1.close()
                c2.close()


if __name__ == "__main__":
    unittest.main()