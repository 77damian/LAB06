"""Checks for H2 SQLite collector integration."""

from functools import wraps
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def exercise(test):
    @wraps(test)
    def wrapped(self, *args, **kwargs):
        try:
            return test(self, *args, **kwargs)
        except NotImplementedError as error:
            self.skipTest(str(error))
    return wrapped


def reading(value=21.0, time="2026-01-01T12:00:00+00:00"):
    return {
        "time": time,
        "room": "laboratory",
        "sensor_id": "station-01",
        "metric": "temperature",
        "unit": "C",
        "value": value,
    }


class CollectorTasks(unittest.TestCase):
    def setUp(self):
        if not (ROOT / "db.py").exists() or not (ROOT / "schema.sql").exists():
            self.skipTest("H1 db.py and schema.sql must be merged before H2 tests")

        from sqlite_sink import SqliteSink

        self.SqliteSink = SqliteSink
        self.temporary = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temporary.name) / "sensors.db")

    def tearDown(self):
        self.temporary.cleanup()

    def row_count(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
        finally:
            conn.close()

    @exercise
    def test_H2_batches_by_size(self):
        sink = self.SqliteSink(self.path, batch_size=3, flush_seconds=60)
        try:
            sink.write(reading(20.0))
            sink.write(reading(21.0))
            self.assertEqual(self.row_count(), 0)

            sink.write(reading(22.0))
            self.assertEqual(self.row_count(), 3)
            self.assertEqual(sink.written_count, 3)
        finally:
            sink.close()

    @exercise
    def test_H2_batches_by_time(self):
        sink = self.SqliteSink(self.path, batch_size=50, flush_seconds=2)
        now = [100.0]
        sink._monotonic = lambda: now[0]
        sink._last_flush = 100.0

        try:
            sink.write(reading(20.0))
            self.assertEqual(self.row_count(), 0)

            now[0] = 102.0
            sink.write(reading(21.0))
            self.assertEqual(self.row_count(), 2)
        finally:
            sink.close()

    @exercise
    def test_H2_close_flushes_buffer_and_is_idempotent(self):
        sink = self.SqliteSink(self.path, batch_size=50, flush_seconds=60)
        sink.write(reading(20.0))

        sink.close()
        sink.close()

        self.assertEqual(self.row_count(), 1)
        self.assertEqual(sink.written_count, 1)

    @exercise
    def test_H2_lock_recovery_keeps_all_readings(self):
        sink = self.SqliteSink(self.path, batch_size=50, flush_seconds=60)
        locker = sqlite3.connect(self.path, timeout=0)
        locker.execute("BEGIN EXCLUSIVE")

        sink.write(reading(20.0))

        def release_lock(_delay):
            locker.rollback()
            locker.close()

        sink._retry_sleep = release_lock
        sink.flush()

        self.assertEqual(self.row_count(), 1)
        self.assertEqual(sink.written_count, 1)
        sink.close()

    @exercise
    def test_H2_retries_database_startup_then_recovers(self):
        import sqlite_sink

        fake_conn = Mock()

        clock = [0.0]
        sleeps = []
        with patch.object(sqlite_sink.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(sqlite_sink.time, "sleep", side_effect=lambda delay: sleeps.append(delay)), \
             patch.object(sqlite_sink, "connect_writer",
                          side_effect=[sqlite3.OperationalError("database is locked"),
                                       fake_conn]) as opener:
            sink = self.SqliteSink(self.path)

        self.assertEqual(opener.call_count, 2)
        self.assertTrue(sleeps)
        self.assertFalse(sink._closed)
        sink.close()

    @exercise
    def test_H2_normalizes_timestamp_to_utc(self):
        sink = self.SqliteSink(self.path, batch_size=1)
        try:
            sink.write(reading(time="2026-01-01T14:00:00+02:00"))

            conn = sqlite3.connect(self.path)
            try:
                row = conn.execute(
                    "SELECT time, ts_ms FROM readings"
                ).fetchone()
            finally:
                conn.close()

            self.assertEqual(row[0], "2026-01-01T12:00:00+00:00")
            expected_ms = int(datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
            self.assertEqual(row[1], expected_ms)
        finally:
            sink.close()


if __name__ == "__main__":
    unittest.main()
