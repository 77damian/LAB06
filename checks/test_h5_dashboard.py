"""Unit and contract tests for task H5 (dashboard_helpers, mock_store, dashboard)."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from functools import wraps
import io
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from dashboard_helpers import (
    RANGE_CHOICES,
    apply_store_fetch,
    build_chart_columns,
    choose_bucket,
    format_number,
    freshness,
    load_series_view,
    points_to_csv,
    range_for_choice,
    round_down_to_interval,
)
import mock_store

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None

ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc


def exercise(test):
    """A placeholder is visible as skipped; all other exceptions still fail."""

    @wraps(test)
    def wrapped(self, *args, **kwargs):
        try:
            return test(self, *args, **kwargs)
        except NotImplementedError as error:
            self.skipTest(str(error))

    return wrapped


class DashboardHelpersTests(unittest.TestCase):
    @exercise
    def test_H5_range_for_choice_and_errors(self):
        now = datetime(2026, 11, 21, 14, 0, tzinfo=UTC)
        self.assertEqual(set(RANGE_CHOICES.keys()), {"Last 1 hour", "Last 6 hours", "Last 24 hours"})

        start_1h, end_1h = range_for_choice("Last 1 hour", now)
        self.assertEqual(end_1h, now)
        self.assertEqual(start_1h, now - timedelta(hours=1))

        start_24h, end_24h = range_for_choice("Last 24 hours", now)
        self.assertEqual(end_24h, now)
        self.assertEqual(start_24h, now - timedelta(hours=24))

        with self.assertRaises(ValueError):
            range_for_choice("Last 48 hours", now)

        with self.assertRaises(ValueError):
            range_for_choice("Last 1 hour", datetime(2026, 11, 21, 14, 0))

    @exercise
    def test_H5_choose_bucket_examples(self):
        end = datetime(2026, 11, 21, 14, 0, tzinfo=UTC)

        self.assertEqual(choose_bucket(end - timedelta(minutes=10), end), "raw")
        self.assertEqual(choose_bucket(end - timedelta(minutes=15), end), "raw")
        self.assertEqual(choose_bucket(end - timedelta(hours=1), end), "10s")
        self.assertEqual(choose_bucket(end - timedelta(hours=6), end), "1m")
        self.assertEqual(choose_bucket(end - timedelta(hours=24), end), "5m")
        self.assertEqual(choose_bucket(end - timedelta(days=60), end), "1h")

        with self.assertRaises(ValueError):
            choose_bucket(end, end)

    @exercise
    def test_H5_format_number(self):
        self.assertEqual(format_number(None), "—")
        self.assertEqual(format_number(None, digits=1, unit="C"), "—")
        self.assertEqual(format_number(21.4321, 2, "C"), "21.43 C")
        self.assertEqual(format_number(21.4321, 1), "21.4")

    @exercise
    def test_H5_build_chart_columns_equal_lengths_and_empty(self):
        empty = build_chart_columns([], moving_average_samples=3, show_trend=True)
        self.assertEqual(
            empty,
            {"Time (UTC)": [], "Measurement": [], "Moving average": [], "Linear trend": []},
        )

        t0 = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
        points = [
            {"time": t0 + timedelta(minutes=i), "value": float(v)}
            for i, v in enumerate([10.0, 20.0, 30.0, 40.0])
        ]
        cols = build_chart_columns(points, moving_average_samples=3, show_trend=True)
        self.assertEqual(len(cols["Time (UTC)"]), 4)
        self.assertEqual(len(cols["Measurement"]), 4)
        self.assertEqual(cols["Moving average"], [10.0, 15.0, 20.0, 30.0])
        self.assertEqual([round(v, 4) for v in cols["Linear trend"]], [10.0, 20.0, 30.0, 40.0])

        base_only = build_chart_columns(points, moving_average_samples=None, show_trend=False)
        self.assertEqual(set(base_only.keys()), {"Time (UTC)", "Measurement"})

    @exercise
    def test_H5_points_to_csv(self):
        series = {"room": "laboratory", "sensor_id": "station-01", "metric": "temperature"}
        t0 = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
        points = [
            {"time": t0, "value": 21.5},
            {"time": t0 + timedelta(seconds=5), "value": 21.75},
        ]
        csv_text = points_to_csv(series, "C", points)
        rows = list(csv.reader(io.StringIO(csv_text)))
        self.assertEqual(rows[0], ["time", "room", "sensor_id", "metric", "unit", "value"])
        self.assertEqual(
            rows[1],
            ["2026-11-21T12:00:00+00:00", "laboratory", "station-01", "temperature", "C", "21.5"],
        )
        self.assertEqual(len(rows), 3)

        empty_rows = list(csv.reader(io.StringIO(points_to_csv(series, "C", []))))
        self.assertEqual(empty_rows, [["time", "room", "sensor_id", "metric", "unit", "value"]])

    @exercise
    def test_H5_freshness_all_four_cases(self):
        now = datetime(2026, 11, 21, 14, 5, 0, tzinfo=UTC)

        self.assertEqual(
            freshness({"database": "ok", "total_readings": 0, "last_reading_time": None}, now),
            ("info", "Waiting for the first reading."),
        )

        recent = {
            "database": "ok",
            "total_readings": 100,
            "last_reading_time": now - timedelta(seconds=3.2),
        }
        self.assertEqual(
            freshness(recent, now, stale_after_seconds=30.0),
            ("success", "Recent reading: 3.2 s old."),
        )

        stale = {
            "database": "ok",
            "total_readings": 100,
            "last_reading_time": now - timedelta(seconds=95),
        }
        self.assertEqual(
            freshness(stale, now, stale_after_seconds=30.0),
            ("warning", "Stale data: no reading for 95 s. Is the collector running?"),
        )

        future = {
            "database": "ok",
            "total_readings": 100,
            "last_reading_time": now + timedelta(seconds=5),
        }
        self.assertEqual(
            freshness(future, now, stale_after_seconds=30.0),
            ("warning", "Timestamp is in the future. Check the clocks."),
        )

    @exercise
    def test_H5_round_down_to_interval(self):
        dt = datetime(2026, 11, 21, 14, 5, 13, 456000, tzinfo=UTC)
        self.assertEqual(
            round_down_to_interval(dt, 5),
            datetime(2026, 11, 21, 14, 5, 10, tzinfo=UTC),
        )


class MockStoreContractTests(unittest.TestCase):
    @exercise
    def test_H5_mock_store_series_and_queries(self):
        series_list = mock_store.list_series(None)
        self.assertEqual(len(series_list), 2)
        first = series_list[0]
        series = {
            "room": first["room"],
            "sensor_id": first["sensor_id"],
            "metric": first["metric"],
        }

        latest = mock_store.get_latest(None, series, scale=2.0, offset=1.0)
        self.assertIsNotNone(latest)
        self.assertIn("time", latest)
        self.assertIn("value", latest)

        end = first["last_time"] + timedelta(seconds=1)
        start = end - timedelta(hours=6)
        raw_points = mock_store.get_readings(
            None, series, end - timedelta(minutes=10), end, bucket="raw"
        )
        self.assertTrue(len(raw_points) > 0)
        self.assertEqual(set(raw_points[0].keys()), {"time", "value"})

        bucketed = mock_store.get_readings(None, series, start, end, bucket="5m")
        self.assertTrue(len(bucketed) > 0)
        self.assertEqual(set(bucketed[0].keys()), {"time", "value", "min", "max", "count"})

        summary = mock_store.get_summary(None, series, start, end)
        self.assertGreater(summary["count"], 0)
        self.assertIsNotNone(summary["slope_per_minute"])

        quality = mock_store.get_quality(None, series, start, end, expected_interval_seconds=5.0)
        self.assertGreaterEqual(len(quality["gaps"]), 1)

        health = mock_store.get_health(None)
        self.assertEqual(health["database"], "ok")
        self.assertGreater(health["total_readings"], 0)

    @exercise
    def test_H5_mock_store_errors(self):
        unknown = {"room": "kitchen", "sensor_id": "s-99", "metric": "temperature"}
        now = datetime(2026, 11, 21, 14, 0, tzinfo=UTC)
        with self.assertRaises(mock_store.SeriesNotFound):
            mock_store.get_latest(None, unknown)
        with self.assertRaises(mock_store.SeriesNotFound):
            mock_store.get_readings(None, unknown, now - timedelta(hours=1), now)
        with self.assertRaises(mock_store.InvalidQuery):
            mock_store.get_readings(
                None,
                {"room": "laboratory", "sensor_id": "station-01", "metric": "temperature"},
                now,
                now,
            )


class MockedDashboardStateTests(unittest.TestCase):
    @exercise
    def test_H5_store_error_keeps_last_good_view_and_handles_empty_and_missing(self):
        series = {"room": "laboratory", "sensor_id": "station-01", "metric": "temperature"}
        end = mock_store.list_series(None)[0]["last_time"] + timedelta(seconds=1)
        start = end - timedelta(hours=1)
        state: dict = {}

        # 1. Success populates state
        res_ok = load_series_view(
            mock_store,
            None,
            series,
            start,
            end,
            scale=1.0,
            offset=0.0,
            expected_interval_seconds=5.0,
            state=state,
        )
        self.assertEqual(res_ok["warnings"], [])
        self.assertEqual(res_ok["infos"], [])
        self.assertIsNotNone(res_ok["view"])
        good_view = res_ok["view"]

        # 2. DatabaseUnavailable preserves last good view and emits a warning
        class FailingStore:
            def get_latest(self, *args, **kwargs):
                raise mock_store.DatabaseUnavailable("database is locked")

        res_err = load_series_view(
            FailingStore(),
            None,
            series,
            start,
            end,
            scale=1.0,
            offset=0.0,
            expected_interval_seconds=5.0,
            state=state,
        )
        self.assertEqual(res_err["view"], good_view)
        self.assertEqual(len(res_err["warnings"]), 1)

        # 3. SeriesNotFound returns None view and info message
        class MissingSeriesStore:
            def get_latest(self, *args, **kwargs):
                raise mock_store.SeriesNotFound("missing")

        res_missing = load_series_view(
            MissingSeriesStore(),
            None,
            series,
            start,
            end,
            scale=1.0,
            offset=0.0,
            expected_interval_seconds=5.0,
            state=state,
        )
        self.assertIsNone(res_missing["view"])
        self.assertEqual(res_missing["infos"], ["No data for this series."])

        # 4. Empty data range for a known series
        empty_start = datetime(2000, 1, 1, 0, 0, tzinfo=UTC)
        empty_end = datetime(2000, 1, 1, 1, 0, tzinfo=UTC)
        res_empty = load_series_view(
            mock_store,
            None,
            series,
            empty_start,
            empty_end,
            scale=1.0,
            offset=0.0,
            expected_interval_seconds=5.0,
            state={},
        )
        self.assertEqual(res_empty["view"]["readings"], [])
        self.assertEqual(res_empty["view"]["summary"]["count"], 0)

        # 5. Direct apply_store_fetch keeps prior value on StoreError
        direct_state = {"health": {"database": "ok", "total_readings": 5}}
        val, warn, info = apply_store_fetch(
            direct_state,
            "health",
            lambda: (_ for _ in ()).throw(mock_store.DatabaseUnavailable("offline")),
        )
        self.assertEqual(val, {"database": "ok", "total_readings": 5})
        self.assertIsNotNone(warn)
        self.assertIsNone(info)


@unittest.skipIf(AppTest is None, "streamlit is not installed in this environment.")
class DashboardAppSmokeTests(unittest.TestCase):
    @exercise
    def test_H5_streamlit_apptest_smoke_with_mock_backend(self):
        with patch.dict(os.environ, {"STORE_BACKEND": "mock"}):
            app = AppTest.from_file(str(ROOT / "dashboard.py"))
            app.run(timeout=45)
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, "Room Sensors Monitoring")
            self.assertEqual(len(app.metric), 9)


if __name__ == "__main__":
    unittest.main()
