"""Checks for the PyTorch forecast (forecast.py, train_forecast.py)."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import unittest

import forecast
import train_forecast

ROOT = Path(__file__).resolve().parents[1]
HAS_TORCH = importlib.util.find_spec("torch") is not None
ANCHOR = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
LAB_TEMPERATURE = {"room": "laboratory", "sensor_id": "station-01", "metric": "temperature"}


def points(ages_and_values):
    return [{"time": ANCHOR - timedelta(seconds=a), "value": v} for a, v in ages_and_values]


def sensors(name):
    return json.loads((ROOT / "config" / name).read_text(encoding="utf-8"))["simulation"]["sensors"]


class DataTests(unittest.TestCase):
    def test_bins_average_and_are_ordered_oldest_first(self):
        data = points([(25, 1.0), (21, 3.0), (15, 5.0), (5, 7.0), (0, 9.0)])
        self.assertEqual(forecast.bin_history(data, ANCHOR, 10, window=3), [2.0, 5.0, 8.0])

    def test_points_outside_the_window_are_ignored(self):
        data = points([(100, 50.0), (-5, 50.0), (15, 1.0), (5, 2.0)])
        self.assertEqual(forecast.bin_history(data, ANCHOR, 10, window=2), [1.0, 2.0])

    def test_small_holes_are_interpolated(self):
        data = points([(35, 1.0), (5, 4.0)])
        self.assertEqual(forecast.bin_history(data, ANCHOR, 10, window=4), [1.0, 2.0, 3.0, 4.0])

    def test_too_little_data_is_refused(self):
        with self.assertRaises(forecast.ForecastUnavailable):
            forecast.bin_history(points([(5, 1.0)]), ANCHOR, 10, window=4)
        with self.assertRaises(forecast.ForecastUnavailable):
            forecast.bin_history([], ANCHOR, 10, window=2)

    def test_time_scale_comes_from_the_collector_config(self):
        config = ROOT / "config"
        self.assertEqual(forecast.load_time_scale(config / "simulation_demo.json", LAB_TEMPERATURE), 144)
        self.assertEqual(forecast.load_time_scale(config / "simulation_24h.json", LAB_TEMPERATURE), 1)
        with self.assertRaises(forecast.ForecastUnavailable):
            forecast.load_time_scale(config / "missing.json", LAB_TEMPERATURE)

    def test_generated_data_is_deterministic_per_seed(self):
        sensor = sensors("simulation_24h.json")[0]
        first = train_forecast.generate_bins(sensor, seed=7, days=1)
        self.assertEqual(len(first), 96)
        self.assertEqual(first, train_forecast.generate_bins(sensor, seed=7, days=1))
        self.assertNotEqual(first, train_forecast.generate_bins(sensor, seed=8, days=1))


@unittest.skipUnless(HAS_TORCH, "PyTorch is not installed in this environment.")
class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = forecast.load_models()

    def test_every_configured_series_has_a_model(self):
        for name in ("simulation_24h.json", "simulation_demo.json"):
            for sensor in sensors(name):
                self.assertIn(forecast.series_name(sensor), self.models)

    def test_saved_models_beat_the_naive_forecast_on_unseen_data(self):
        for sensor in sensors("simulation_24h.json"):
            model = self.models[forecast.series_name(sensor)]
            bins = train_forecast.generate_bins(sensor, seed=123_456, days=5)
            model_error = naive_error = 0.0
            for start in range(0, len(bins) - forecast.WINDOW - forecast.HORIZON, 7):
                history = bins[start : start + forecast.WINDOW]
                actual = bins[start + forecast.WINDOW + forecast.HORIZON - 1]
                model_error += abs(forecast.predict(model, history)[-1] - actual)
                naive_error += abs(history[-1] - actual)
            self.assertLess(model_error, naive_error, forecast.series_name(sensor))

    def test_forecast_times_follow_the_latest_reading(self):
        step = forecast.STEP_SECONDS / 144
        data = points([(i, 21.0) for i in range(int(forecast.WINDOW * step) + 1)])
        result = forecast.make_forecast(self.models, LAB_TEMPERATURE, data, ANCHOR, 144)
        self.assertEqual(len(result["history"]), forecast.WINDOW)
        self.assertEqual(len(result["forecast"]), forecast.HORIZON)
        self.assertLess(result["history"][-1]["time"], ANCHOR)
        self.assertEqual(result["forecast"][0]["time"], ANCHOR + timedelta(seconds=step / 2))

    def test_unknown_series_is_refused(self):
        unknown = {"room": "kitchen", "sensor_id": "x", "metric": "temperature"}
        with self.assertRaises(forecast.ForecastUnavailable):
            forecast.make_forecast(self.models, unknown, [], ANCHOR, 1)


if __name__ == "__main__":
    unittest.main()
