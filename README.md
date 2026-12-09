# Room sensors: collector, dashboard and forecast

A small monitoring system for simulated room sensors (temperature, humidity, pressure):
a **collector** writes readings to SQLite, a **Streamlit dashboard** shows them, and a small
**PyTorch** model draws a 3-hour forecast of the selected series.

## How to run

### With Docker (recommended)

Requires Docker Desktop (or Docker Engine with Compose v2).

```bash
git clone https://github.com/77damian/LAB06.git
cd LAB06
cp .env.example .env
```

In `.env` set demo mode (one simulated day in about 10 real minutes):

```
COLLECTOR_CONFIG=config/simulation_demo.json
```

```bash
docker compose up --build
```

Open <http://localhost:8501>. After about 100 seconds of data the **Forecast (neural network)**
block appears under the chart (solid line: the last 4 h, dashed line: the next 3 h).

The first build downloads PyTorch (about 200 MB); if `pip` reports a hash mismatch, run the command again.
If port 8501 is busy, set `DASHBOARD_PORT=8502` in `.env`.

Stop: `docker compose stop` (data is kept) or `docker compose down -v` (deletes the data).

### Without Docker

Python 3.10+ (standard CPython, tested with 3.13).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dashboard.txt
pip install -r requirements-forecast.txt --index-url https://download.pytorch.org/whl/cpu
```

Run in two terminals (bash syntax; in PowerShell use `$env:NAME="value"`):

```bash
# terminal 1: collector
DB_PATH=live.db python run.py config/simulation_demo.json

# terminal 2: dashboard
DB_PATH=live.db COLLECTOR_CONFIG=config/simulation_demo.json streamlit run dashboard.py
```

## Tests

```bash
python -m unittest discover -s checks -p "test_*.py"
```

## More

- [docs/08_H1_RUNBOOK.md](docs/08_H1_RUNBOOK.md): Docker, demo mode, the real 24 h run, environment variables
- [docs/07_DASHBOARD_VIZUALIZATION.md](docs/07_DASHBOARD_VIZUALIZATION.md): dashboard architecture
- Forecast: `train_forecast.py` trains the model (about 1 minute on a CPU), `forecast.py` runs it,
  weights are committed in `models/`.
