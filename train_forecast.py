"""Generate data with RealisticModel and train one forecast network per series.

    python train_forecast.py

Training, validation and test data come from independent random seeds, none equal
to the seed in the config, so the reported errors are on data never seen before.
Writes models/forecast.pt and models/forecast_metrics.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import forecast
from realistic_model import RealisticModel

ROOT = Path(__file__).resolve().parent
SAMPLE_SECONDS = 60
TRAIN_RUNS = 12
RUN_DAYS = 60
# Steps ahead reported in the metrics: 15 minutes, 1 hour, 3 hours of model time.
REPORT_STEPS = {"15min": 1, "1h": 4, "3h": 12}


def generate_bins(sensor: dict, seed: int, days: int) -> list[float]:
    """Call RealisticModel every SAMPLE_SECONDS and average into forecast steps."""
    model = RealisticModel({**sensor, "seed": seed, "time_scale": 1})
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    per_bin = forecast.STEP_SECONDS // SAMPLE_SECONDS
    bins = []
    for index in range(days * 86_400 // forecast.STEP_SECONDS):
        first = index * per_bin
        total = sum(
            model.value(start + timedelta(seconds=(first + k) * SAMPLE_SECONDS))
            for k in range(per_bin)
        )
        bins.append(total / per_bin)
    return bins


def _windows(runs: list[list[float]]):
    """Cut each run into (history, future) pairs; pairs never cross two runs."""
    import torch

    size = forecast.WINDOW + forecast.HORIZON
    data = torch.cat(
        [torch.tensor(run, dtype=torch.float64).unfold(0, size, 1) for run in runs]
    ).float()
    return data[:, : forecast.WINDOW], data[:, forecast.WINDOW :]


def train_series(sensor: dict, epochs: int, runs: int, days: int) -> dict:
    import torch

    base_seed = int(sensor["seed"]) * 1000
    torch.manual_seed(base_seed)
    x_train, y_train = _windows([generate_bins(sensor, base_seed + i, days) for i in range(runs)])
    x_val, y_val = _windows([generate_bins(sensor, base_seed + 500, days)])
    x_test, y_test = _windows([generate_bins(sensor, base_seed + 900, days)])

    mean = float(x_train.mean())
    std = float(x_train.std())
    noise = float(sensor["noise_std"])
    network = forecast.build_network()
    optimiser = torch.optim.Adam(network.parameters(), lr=3e-3)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(optimiser, epochs)
    best_loss, best_state = float("inf"), None

    for _ in range(epochs):
        network.train()
        for batch in torch.randperm(len(x_train)).split(512):
            inputs = x_train[batch]
            # Live data has fewer samples per step than training data, so it is
            # noisier. Add a random amount of sensor noise to cover that.
            inputs = inputs + torch.randn_like(inputs) * noise * torch.rand(len(inputs), 1)
            output = forecast.predict_batch(network, inputs, mean, std)
            loss = torch.mean(((output - y_train[batch]) / std) ** 2)
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
        schedule.step()

        network.eval()
        with torch.no_grad():
            val = float(torch.mean((forecast.predict_batch(network, x_val, mean, std) - y_val) ** 2))
        if val < best_loss:
            best_loss = val
            best_state = {k: v.clone() for k, v in network.state_dict().items()}

    network.load_state_dict(best_state)
    network.eval()
    with torch.no_grad():
        error = (forecast.predict_batch(network, x_test, mean, std) - y_test).abs()
    # Baseline: "the value stays what it is now".
    naive = (x_test[:, -1:] - y_test).abs()

    return {
        "state": best_state,
        "mean": mean,
        "std": std,
        "test_mae": {k: float(error[:, s - 1].mean()) for k, s in REPORT_STEPS.items()},
        "naive_mae": {k: float(naive[:, s - 1].mean()) for k, s in REPORT_STEPS.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=str(ROOT / "config" / "simulation_24h.json"))
    parser.add_argument("--output", default=str(forecast.MODEL_PATH))
    parser.add_argument("--epochs", type=int, default=40)
    args = parser.parse_args()

    import torch

    sensors = json.loads(Path(args.config).read_text(encoding="utf-8"))["simulation"]["sensors"]
    checkpoint = {
        "window": forecast.WINDOW,
        "horizon": forecast.HORIZON,
        "step_seconds": forecast.STEP_SECONDS,
        "series": {},
    }
    metrics = {}
    for sensor in sensors:
        if sensor.get("model") != "realistic":
            continue
        name = forecast.series_name(sensor)
        result = train_series(sensor, args.epochs, TRAIN_RUNS, RUN_DAYS)
        naive = result.pop("naive_mae")
        checkpoint["series"][name] = result
        metrics[name] = {"model_mae": result["test_mae"], "naive_mae": naive}
        print(name)
        for horizon, value in result["test_mae"].items():
            print(f"  +{horizon:<6} model MAE {value:.3f}   naive MAE {naive[horizon]:.3f}")

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    torch.save(checkpoint, output)
    output.with_name(output.stem + "_metrics.json").write_text(
        json.dumps(metrics, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Saved {output}")


if __name__ == "__main__":
    main()
