# 08 — H1 runbook: database, Docker, 24h run

Owner: Arseni Fayeu (H1). Contract: section 3, 6 and 7 of `07_DASHBOARD_VIZUALIZATION.md`.

## Files

| File | Job |
|---|---|
| `schema.sql` | the `readings` table and index (section 3) |
| `db.py` | `connect_writer(path)`, `connect_readonly(path)` (WAL, busy timeout 5000 ms) |
| `config/simulation_24h.json` | 4 channels, 37 440 rows per day, `max_readings: null` |
| `Dockerfile.collector`, `Dockerfile.dashboard`, `docker-compose.yml` | the two containers and the `dbdata` volume |
| `.env.example`, `.dockerignore`, `requirements-dashboard.txt` | settings and image inputs |
| `checks/test_h1_infra.py` | tests |

## Start (three commands)

```bash
cp .env.example .env
docker compose up --build
# open http://localhost:8501
```

The collector needs `sqlite_sink.py` (H2) and the dashboard needs `dashboard.py` (H5) in the image; until both are merged the matching container does not start.

Stop with `docker compose stop` (data stays). `docker compose down -v` deletes the data.

## Tests

```bash
python -m unittest discover -s checks -p "test_h1_infra.py" -v
H1_SMOKE=1 python -m unittest discover -s checks -p "test_h1_infra.py" -v   # also compose up/down (needs dashboard.py)
```

## The real 24 h run (H1 does it personally)

Start only after H2, H3 and H5 are merged and `docker compose up` works. Keep the computer awake.

1. Note the start: time, `docker compose ps`, row count:
   `docker compose exec collector python -c "import sqlite3;print(sqlite3.connect('/data/sensors.db').execute('select count(*) from readings').fetchone())"`
2. During the run: `docker compose logs -f collector`; write down any restart (`docker compose ps`).
3. At the end: the same row count (expected about 37 440), the last lines of the log, and the backup:
   `docker compose cp collector:/data/sensors.db ./sensors_backup.db`

## Known notes

- `config/simulation_24h.json` now uses the H3 `realistic` model (`time_scale: 1`, a real day).

## Demo mode (one simulated day in about 10 minutes)

```bash
cp .env.example .env
# in .env set:  COLLECTOR_CONFIG=config/simulation_demo.json
docker compose up --build
# open http://localhost:8501  (Last 1 hour, pick a series; the daily curve builds up live)
```

`simulation_demo.json` is the 24h config with `time_scale: 144` and faster sampling (1/2/5 s). Stored timestamps stay real UTC; only the model's phase is accelerated, so the x axis shows ~10 real minutes that contain a full simulated day. Switch back to `config/simulation_24h.json` for the real run. Reset the data with `docker compose down -v`.
- The dashboard healthcheck uses Python instead of `curl` (the slim image has no curl).

## Forecast (PyTorch)

The dashboard predicts the selected series 3 hours of model time ahead (about 75 s in demo mode, 3 h in the real run). It needs 4 hours of model time of recent data first (about 100 s in demo mode).

- `forecast.py`: data preparation, network, inference.
- `train_forecast.py`: generates data with `RealisticModel` and trains one small network per series.
- `models/forecast.pt`: trained weights; errors compared with "value stays the same" are in `models/forecast_metrics.json`.

```bash
python -m venv .venv                 # a standard CPython, not the MSYS2 one
.venv/Scripts/pip install -r requirements-forecast.txt --index-url https://download.pytorch.org/whl/cpu
.venv/Scripts/pip install -r requirements-dashboard.txt
.venv/Scripts/python train_forecast.py   # only after changing the generator or sensor settings
```

The dashboard reads `time_scale` from `COLLECTOR_CONFIG`, so it must match the config the collector runs with. The model is trained and tested on generated data only; its errors say nothing about real sensors.

