"""Deterministic 'fake weather' generator for room sensor channels."""

from datetime import datetime, timezone
from math import isfinite, pi, sin, sqrt
import random


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _hour_float_utc(dt: datetime) -> float:
    return (
        dt.hour
        + dt.minute / 60.0
        + dt.second / 3_600.0
        + dt.microsecond / 3_600_000_000.0
    )


class RealisticModel:
    """Produces daily-shaped readings with slow mean-reverting drift and jitter."""

    def __init__(self, sensor: dict) -> None:
        self.metric: str = sensor["metric"]
        self.base: float = float(sensor["mean"])
        self.noise_std: float = float(sensor["noise_std"])
        self.seed: int = int(sensor["seed"])
        self.daily_amplitude: float = float(sensor.get("daily_amplitude", 2.0))
        self.peak_hour_utc: float = float(sensor.get("peak_hour_utc", 15.0))
        self.time_scale: float = float(sensor.get("time_scale", 1.0))

        self._rng = random.Random(self.seed)
        self._first_real_time: datetime | None = None
        self._last_model_time: datetime | None = None

        # Ornstein-Uhlenbeck slow drift state (in metric units)
        self._drift: float = 0.0
        # Time constant (tau) in hours: slow multi-hour wandering
        self._tau_hours: float = 6.0
        # Drift volatility per sqrt(hour)
        self._drift_sigma_per_sqrt_hr: float = max(self.noise_std * 1.5, 0.15)
        # Coupling factor from temperature daily cycle to relative humidity (%/C)
        self._humidity_temp_coupling: float = 2.0

    def _effective_model_time(self, when: datetime) -> datetime:
        when_utc = _ensure_utc(when)
        if self._first_real_time is None:
            self._first_real_time = when_utc
            return when_utc
        elapsed_seconds = (when_utc - self._first_real_time).total_seconds()
        scaled_seconds = elapsed_seconds * self.time_scale
        return datetime.fromtimestamp(
            self._first_real_time.timestamp() + scaled_seconds,
            tz=timezone.utc,
        )

    def _step_drift(self, model_time: datetime) -> None:
        if self._last_model_time is None:
            self._last_model_time = model_time
            return
        dt_hours = max(
            0.0,
            (model_time - self._last_model_time).total_seconds() / 3_600.0,
        )
        self._last_model_time = model_time
        if dt_hours == 0.0:
            return
        theta = 1.0 / self._tau_hours
        z = self._rng.gauss(0.0, 1.0)
        self._drift = (
            self._drift
            + (-theta * self._drift) * dt_hours
            + self._drift_sigma_per_sqrt_hr * sqrt(dt_hours) * z
        )

    def _daily_temp_cycle(self, hour_utc: float) -> float:
        # Peak at peak_hour_utc (default 15:00 -> phase 0 at 15:00, -amplitude at 03:00)
        angle = 2.0 * pi * (hour_utc - (self.peak_hour_utc - 6.0)) / 24.0
        return self.daily_amplitude * sin(angle)

    def value(self, when: datetime) -> float:
        """Return next sensor value corresponding to real timestamp `when`."""
        model_time = self._effective_model_time(when)
        self._step_drift(model_time)

        hour_utc = _hour_float_utc(model_time)
        jitter = self._rng.gauss(0.0, self.noise_std) if self.noise_std > 0 else 0.0

        if self.metric == "temperature":
            cycle = self._daily_temp_cycle(hour_utc)
            raw = self.base + cycle + self._drift + jitter
        elif self.metric == "humidity":
            # Opposite to daily temperature cycle (T_cycle = T(t) - base without drift/noise)
            temp_cycle = self._daily_temp_cycle(hour_utc)
            raw = (
                self.base
                - self._humidity_temp_coupling * temp_cycle
                + self._drift
                + jitter
            )
            raw = min(max(raw, 0.0), 100.0)
        elif self.metric == "pressure":
            # Gentle twice-a-day atmospheric wave + slow drift + jitter
            semi_diurnal = 0.5 * sin(2.0 * pi * hour_utc / 12.0)
            raw = self.base + semi_diurnal + self._drift + jitter
            raw = max(raw, 0.0)
        else:
            raise ValueError(f"Unsupported metric for realistic model: {self.metric!r}")

        result = float(raw)
        if not isfinite(result):
            raise ValueError(f"Generated non-finite value for metric {self.metric!r}.")
        return result
