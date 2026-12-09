"""Short-term forecast of one sensor series with a small PyTorch network.

The network sees the last WINDOW steps of a series and predicts the next HORIZON
steps. A step is STEP_SECONDS of *model* time, so with a collector running at
time_scale=144 one step lasts 900 / 144 = 6.25 real seconds.

Time of day is deliberately not an input: in demo mode the daily phase depends on
when the collector started, which the database does not record. The network has
to infer the phase from the recent values themselves.

torch is imported inside the functions that need it, so the data preparation
below works (and is testable) without PyTorch installed.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
from typing import Any

STEP_SECONDS = 900          # 15 minutes of model time
WINDOW = 16                 # 4 hours of history
HORIZON = 12                # 3 hours ahead
MAX_MISSING_BINS = 2
MODEL_PATH = Path(__file__).resolve().parent / "models" / "forecast.pt"


class ForecastUnavailable(Exception):
    """A forecast cannot be made; the message says why and is shown to the user."""


def series_name(series: dict[str, str]) -> str:
    return f"{series['room']}/{series['sensor_id']}/{series['metric']}"


def load_time_scale(config_path: str | Path, series: dict[str, str]) -> float:
    """Read the series' time_scale from the collector's JSON configuration."""
    try:
        config = json.loads(Path(config_path).read_text(encoding="utf-8"))
        sensors = config["simulation"]["sensors"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ForecastUnavailable(f"Cannot read the collector config {config_path}: {exc}")
    for sensor in sensors:
        if all(sensor.get(key) == series[key] for key in ("room", "sensor_id", "metric")):
            return float(sensor.get("time_scale", 1.0))
    raise ForecastUnavailable(f"{series_name(series)} is not in {config_path}.")


def bin_history(
    points: list[dict[str, Any]],
    anchor: datetime,
    step_seconds: float,
    window: int = WINDOW,
    max_missing: int = MAX_MISSING_BINS,
) -> list[float]:
    """Average points into `window` equal bins that end at `anchor` (oldest first).

    A few empty bins are filled by linear interpolation (or the nearest value at
    an edge). More than `max_missing` empty bins means there is too little data.
    """
    sums = [0.0] * window
    counts = [0] * window
    for point in points:
        age = (anchor - point["time"]).total_seconds()
        if age < 0:
            continue
        index = window - 1 - int(age // step_seconds)
        if index >= 0:
            sums[index] += point["value"]
            counts[index] += 1

    known = [i for i in range(window) if counts[i]]
    if window - len(known) > max_missing or not known:
        raise ForecastUnavailable(
            f"Not enough recent data: the model needs {window * step_seconds:.0f} s "
            f"of history without long gaps ({len(known)} of {window} steps filled)."
        )

    values = [sums[i] / counts[i] if counts[i] else 0.0 for i in range(window)]
    for i in range(window):
        if counts[i]:
            continue
        left = max((k for k in known if k < i), default=None)
        right = min((k for k in known if k > i), default=None)
        if left is None:
            values[i] = values[right]
        elif right is None:
            values[i] = values[left]
        else:
            share = (i - left) / (right - left)
            values[i] = values[left] + share * (values[right] - values[left])
    return values


def build_network(window: int = WINDOW, horizon: int = HORIZON) -> Any:
    from torch import nn

    return nn.Sequential(
        nn.Linear(window, 64), nn.SiLU(),
        nn.Linear(64, 64), nn.SiLU(),
        nn.Linear(64, horizon),
    )


def predict_batch(network: Any, windows: Any, mean: float, std: float) -> Any:
    """Forecast from a (batch, window) tensor of raw values.

    The network outputs the change relative to the last observed value.
    """
    return windows[:, -1:] + network((windows - mean) / std) * std


def load_models(path: str | Path = MODEL_PATH) -> dict[str, Any]:
    """Load the checkpoint written by train_forecast.py."""
    try:
        import torch
    except ImportError:
        raise ForecastUnavailable("PyTorch is not installed (see requirements-forecast.txt).")
    if not Path(path).is_file():
        raise ForecastUnavailable(f"No trained model at {path}. Run: python train_forecast.py")

    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    models: dict[str, Any] = {}
    for name, entry in checkpoint["series"].items():
        network = build_network(checkpoint["window"], checkpoint["horizon"])
        network.load_state_dict(entry["state"])
        network.eval()
        models[name] = {
            "network": network,
            "mean": entry["mean"],
            "std": entry["std"],
            "test_mae": entry["test_mae"],
            "window": checkpoint["window"],
            "horizon": checkpoint["horizon"],
            "step_seconds": checkpoint["step_seconds"],
        }
    return models


def predict(model: dict[str, Any], history: list[float]) -> list[float]:
    import torch

    with torch.no_grad():
        windows = torch.tensor([history], dtype=torch.float32)
        result = predict_batch(model["network"], windows, model["mean"], model["std"])
    return [float(value) for value in result[0]]


def make_forecast(
    models: dict[str, Any],
    series: dict[str, str],
    points: list[dict[str, Any]],
    anchor: datetime,
    time_scale: float,
) -> dict[str, Any]:
    """Turn raw readings into {"history": [...], "forecast": [...]} points.

    `anchor` is the time of the latest reading. Returned times are real UTC times
    at the centre of each step; values are uncalibrated.
    """
    name = series_name(series)
    if name not in models:
        raise ForecastUnavailable(f"No trained model for {name}.")
    model = models[name]
    if time_scale <= 0:
        raise ForecastUnavailable("time_scale must be positive.")
    step = model["step_seconds"] / time_scale
    history = bin_history(points, anchor, step, window=model["window"])
    future = predict(model, history)

    return {
        "history": [
            {"time": anchor - timedelta(seconds=(len(history) - i - 0.5) * step), "value": value}
            for i, value in enumerate(history)
        ],
        "forecast": [
            {"time": anchor + timedelta(seconds=(i + 0.5) * step), "value": value}
            for i, value in enumerate(future)
        ],
        "step_seconds": step,
        "test_mae": model["test_mae"],
    }
