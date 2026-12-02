from datetime import datetime, timedelta, timezone
from itertools import islice
from math import isfinite
import random
import unittest

from realistic_model import RealisticModel
from run_configuration import validate_simulation
from simulation import sensor_values


def _base_sim_config(sensors: list[dict]) -> dict:
    first = sensors[0]
    return {
        "mode": "simulation",
        "simulation": {"max_readings": None, "sensors": sensors},
        "recording": {"directory": "out", "fsync": False},
        "stream": {"window_size": 10},
        "selection": {
            "room": first["room"],
            "sensor_id": first["sensor_id"],
            "metric": first["metric"],
        },
        "calibration": {"enabled": False, "scale": 1.0, "offset": 0.0},
        "logging": {"level": "INFO", "path": "sim.log"},
    }


class TestH3Generator(unittest.TestCase):
    def test_H3_deterministic_and_seed_sensitivity(self) -> None:
        s1 = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "temperature",
            "interval_seconds": 60.0,
            "mean": 21.0,
            "noise_std": 0.1,
            "seed": 10,
            "model": "realistic",
        }
        s2_other_seed = {**s1, "seed": 99}
        t0 = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
        times = [t0 + timedelta(minutes=i) for i in range(20)]

        it_a = iter(times)
        gen_a = sensor_values(s1, now=lambda: next(it_a))
        vals_a = [next(gen_a) for _ in range(20)]

        it_b = iter(times)
        gen_b = sensor_values(s1, now=lambda: next(it_b))
        vals_b = [next(gen_b) for _ in range(20)]

        it_c = iter(times)
        gen_c = sensor_values(s2_other_seed, now=lambda: next(it_c))
        vals_c = [next(gen_c) for _ in range(20)]

        self.assertEqual(vals_a, vals_b)
        self.assertNotEqual(vals_a, vals_c)

    def test_H3_without_model_matches_legacy_gaussian(self) -> None:
        legacy_sensor = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "temperature",
            "interval_seconds": 5.0,
            "mean": 20.5,
            "noise_std": 0.3,
            "seed": 123,
        }
        rng = random.Random(123)
        expected = [float(rng.gauss(20.5, 0.3)) for _ in range(15)]

        gen = sensor_values(
            legacy_sensor,
            now=lambda: datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc),
        )
        actual = list(islice(gen, 15))
        self.assertEqual(actual, expected)

    def test_H3_daily_cycle_min_near_03_max_near_15(self) -> None:
        sensor = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "temperature",
            "interval_seconds": 600.0,
            "mean": 21.0,
            "noise_std": 0.02,
            "seed": 7,
            "model": "realistic",
            "daily_amplitude": 2.0,
            "peak_hour_utc": 15,
        }
        start = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
        current_time = start
        gen = sensor_values(sensor, now=lambda: current_time)

        samples = []
        for step in range(144):  # co 10 minut przez 24h
            current_time = start + timedelta(minutes=10 * step)
            val = next(gen)
            samples.append((current_time.hour, val))

        min_hour, min_val = min(samples, key=lambda x: x[1])
        max_hour, max_val = max(samples, key=lambda x: x[1])
        self.assertIn(min_hour, {2, 3, 4})
        self.assertIn(max_hour, {14, 15, 16})
        self.assertGreater(max_val - min_val, 2.5)

    def test_H3_humidity_inverse_and_bounds(self) -> None:
        hum_sensor = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "humidity",
            "interval_seconds": 600.0,
            "mean": 50.0,
            "noise_std": 0.05,
            "seed": 12,
            "model": "realistic",
            "daily_amplitude": 2.0,
            "peak_hour_utc": 15,
        }
        start = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
        current_time = start
        gen = sensor_values(hum_sensor, now=lambda: current_time)

        by_hour = {}
        for step in range(144):
            current_time = start + timedelta(minutes=10 * step)
            v = next(gen)
            self.assertGreaterEqual(v, 0.0)
            self.assertLessEqual(v, 100.0)
            by_hour.setdefault(current_time.hour, []).append(v)

        avg_at_3 = sum(by_hour[3]) / len(by_hour[3])
        avg_at_15 = sum(by_hour[15]) / len(by_hour[15])
        self.assertGreater(avg_at_3, avg_at_15)

    def test_H3_interleaving_channels_does_not_alter_series(self) -> None:
        temp = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "temperature",
            "interval_seconds": 5.0,
            "mean": 21.0,
            "noise_std": 0.1,
            "seed": 1,
            "model": "realistic",
        }
        hum = {
            "room": "lab",
            "sensor_id": "s1",
            "metric": "humidity",
            "interval_seconds": 10.0,
            "mean": 45.0,
            "noise_std": 0.2,
            "seed": 2,
            "model": "realistic",
        }
        t0 = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)

        solo_clock = t0
        solo_gen = sensor_values(temp, now=lambda: solo_clock)
        solo_temp = []
        for i in range(10):
            solo_clock = t0 + timedelta(seconds=5 * i)
            solo_temp.append(next(solo_gen))

        shared_clock = t0
        g_temp = sensor_values(temp, now=lambda: shared_clock)
        g_hum = sensor_values(hum, now=lambda: shared_clock)
        interleaved_temp = []
        for i in range(10):
            shared_clock = t0 + timedelta(seconds=5 * i)
            interleaved_temp.append(next(g_temp))
            if i % 2 == 0:
                next(g_hum)

        self.assertEqual(solo_temp, interleaved_temp)

    def test_H3_validate_simulation_time_scale_int_and_float(self) -> None:
        for scale in (1, 144, 2.5):
            cfg = _base_sim_config(
                [
                    {
                        "room": "lab",
                        "sensor_id": "s1",
                        "metric": "temperature",
                        "interval_seconds": 5.0,
                        "mean": 21.0,
                        "noise_std": 0.1,
                        "seed": 1,
                        "model": "realistic",
                        "daily_amplitude": 1.5,
                        "peak_hour_utc": 14,
                        "time_scale": scale,
                    }
                ]
            )
            validate_simulation(cfg)

        invalid_without_model = _base_sim_config(
            [
                {
                    "room": "lab",
                    "sensor_id": "s1",
                    "metric": "temperature",
                    "interval_seconds": 5.0,
                    "mean": 21.0,
                    "noise_std": 0.1,
                    "seed": 1,
                    "daily_amplitude": 1.5,
                }
            ]
        )
        with self.assertRaises(ValueError):
            validate_simulation(invalid_without_model)

    def test_H3_pressure_and_one_million_steps_finite(self) -> None:
        model = RealisticModel(
            {
                "room": "lab",
                "sensor_id": "p1",
                "metric": "pressure",
                "interval_seconds": 1.0,
                "mean": 1013.0,
                "noise_std": 0.05,
                "seed": 77,
                "model": "realistic",
            }
        )
        t0 = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
        min_val = float("inf")
        max_val = float("-inf")

        for step in range(1_000_000):
            val = model.value(t0 + timedelta(seconds=step))
            if not isfinite(val):
                self.fail(f"Non-finite pressure at step {step}: {val}")
            if val < min_val:
                min_val = val
            if val > max_val:
                max_val = val

        self.assertGreater(min_val, 950.0)
        self.assertLess(max_val, 1080.0)


if __name__ == "__main__":
    unittest.main()
