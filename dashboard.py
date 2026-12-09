"""Streamlit read-only sensor monitoring dashboard (task H5).

Environment variables:
    STORE_BACKEND:        'sqlite' (default, uses store.py + db.py) or 'mock' (uses mock_store.py)
    DB_PATH:              Path to SQLite database (default: '/data/sensors.db')
    REFRESH_SECONDS:      Default auto-refresh interval in seconds (default: '5')
    STALE_AFTER_SECONDS:  Age threshold for stale data warning (default: '30')
    COLLECTOR_CONFIG:     Collector config, read for time_scale by the forecast
                          (default: 'config/simulation_24h.json')

Run locally with the mock backend:
    STORE_BACKEND=mock streamlit run dashboard.py
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import inspect
import os
from pathlib import Path
from typing import Any

import streamlit as st

import forecast
from dashboard_helpers import (
    RANGE_CHOICES,
    apply_store_fetch,
    build_chart_columns,
    format_number,
    freshness,
    load_series_view,
    points_to_csv,
    range_for_choice,
    round_down_to_interval,
)

def _env_settings() -> tuple[str, str, int, float]:
    backend_name = os.environ.get("STORE_BACKEND", "sqlite").strip().lower() or "sqlite"
    db_path = os.environ.get("DB_PATH", "/data/sensors.db")
    refresh_seconds = max(1, int(float(os.environ.get("REFRESH_SECONDS", "5"))))
    stale_after_seconds = max(1.0, float(os.environ.get("STALE_AFTER_SECONDS", "30")))
    return backend_name, db_path, refresh_seconds, stale_after_seconds


DEFAULT_REFRESH_SECONDS = _env_settings()[2]


def _load_backend(backend_name: str) -> Any:
    """Import and return the configured read-only store backend module."""
    if backend_name == "mock":
        import mock_store
        return mock_store
    if backend_name == "sqlite":
        import store
        return store
    raise ValueError(f"Unsupported STORE_BACKEND: {backend_name!r}")


@st.cache_resource
def _get_connection(backend_name: str, db_path: str) -> Any:
    """Open one cached read-only database connection for the sqlite backend."""
    if backend_name == "mock":
        return None
    import db
    return db.connect_readonly(db_path)


def _series_dict(series_key: tuple[str, str, str]) -> dict[str, str]:
    return {
        "room": series_key[0],
        "sensor_id": series_key[1],
        "metric": series_key[2],
    }


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_list_series(backend_name: str, db_path: str) -> list[dict[str, Any]]:
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.list_series(conn)


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_get_health(backend_name: str, db_path: str, now_bucket: datetime) -> dict[str, Any]:
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.get_health(conn, now=now_bucket)


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_get_latest(
    backend_name: str,
    db_path: str,
    series_key: tuple[str, str, str],
    scale: float,
    offset: float,
    now_bucket: datetime,
) -> dict[str, Any] | None:
    del now_bucket
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.get_latest(conn, _series_dict(series_key), scale=scale, offset=offset)


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_get_readings(
    backend_name: str,
    db_path: str,
    series_key: tuple[str, str, str],
    start: datetime,
    end: datetime,
    bucket: str,
    scale: float,
    offset: float,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.get_readings(
        conn,
        _series_dict(series_key),
        start,
        end,
        bucket=bucket,
        scale=scale,
        offset=offset,
        limit=limit,
    )


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_get_summary(
    backend_name: str,
    db_path: str,
    series_key: tuple[str, str, str],
    start: datetime,
    end: datetime,
    scale: float,
    offset: float,
) -> dict[str, Any]:
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.get_summary(
        conn,
        _series_dict(series_key),
        start,
        end,
        scale=scale,
        offset=offset,
    )


@st.cache_data(ttl=DEFAULT_REFRESH_SECONDS)
def _cached_get_quality(
    backend_name: str,
    db_path: str,
    series_key: tuple[str, str, str],
    start: datetime,
    end: datetime,
    expected_interval_seconds: float,
) -> dict[str, Any]:
    backend = _load_backend(backend_name)
    conn = _get_connection(backend_name, db_path)
    return backend.get_quality(
        conn,
        _series_dict(series_key),
        start,
        end,
        expected_interval_seconds,
    )


class _CachedStoreProxy:
    """Adapter presenting the store.py interface backed by @st.cache_data wrappers."""

    def __init__(self, backend_name: str, db_path: str, now_bucket: datetime) -> None:
        self._backend_name = backend_name
        self._db_path = db_path
        self._now_bucket = now_bucket

    def get_latest(
        self,
        conn: Any,
        series: dict[str, str],
        scale: float = 1.0,
        offset: float = 0.0,
    ) -> dict[str, Any] | None:
        del conn
        key = (series["room"], series["sensor_id"], series["metric"])
        return _cached_get_latest(
            self._backend_name, self._db_path, key, scale, offset, self._now_bucket
        )

    def get_readings(
        self,
        conn: Any,
        series: dict[str, str],
        start: datetime,
        end: datetime,
        bucket: str = "raw",
        scale: float = 1.0,
        offset: float = 0.0,
        limit: int = 5000,
    ) -> list[dict[str, Any]]:
        del conn
        key = (series["room"], series["sensor_id"], series["metric"])
        return _cached_get_readings(
            self._backend_name, self._db_path, key, start, end, bucket, scale, offset, limit
        )

    def get_summary(
        self,
        conn: Any,
        series: dict[str, str],
        start: datetime,
        end: datetime,
        scale: float = 1.0,
        offset: float = 0.0,
    ) -> dict[str, Any]:
        del conn
        key = (series["room"], series["sensor_id"], series["metric"])
        return _cached_get_summary(
            self._backend_name, self._db_path, key, start, end, scale, offset
        )

    def get_quality(
        self,
        conn: Any,
        series: dict[str, str],
        start: datetime,
        end: datetime,
        expected_interval_seconds: float,
    ) -> dict[str, Any]:
        del conn
        key = (series["room"], series["sensor_id"], series["metric"])
        return _cached_get_quality(
            self._backend_name, self._db_path, key, start, end, expected_interval_seconds
        )


def _render_health_banner(
    health: dict[str, Any] | None,
    now: datetime,
    stale_after_seconds: float,
) -> None:
    if health is None:
        st.warning("Health status is currently unavailable.")
        return
    level, message = freshness(health, now, stale_after_seconds=stale_after_seconds)
    total = health.get("total_readings", 0)
    full_message = f"{message} (Total readings: {total})"
    if level == "success":
        st.success(full_message)
    elif level == "info":
        st.info(full_message)
    elif level == "warning":
        st.warning(full_message)
    else:
        st.error(full_message)


def _render_line_chart(chart_cols: dict[str, list[Any]], metric: str, unit: str) -> None:
    """Draw the series with an auto-scaled y axis (st.line_chart forces zero into it,
    which flattens narrow-range series such as humidity or pressure)."""
    try:
        import altair as alt
        import pandas as pd
    except ImportError:  # keep the dashboard usable without altair
        y_cols = [name for name in chart_cols if name != "Time (UTC)"]
        kwargs: dict[str, Any] = {"x": "Time (UTC)", "y": y_cols}
        if "y_label" in inspect.signature(st.line_chart).parameters:
            kwargs["y_label"] = f"{metric} ({unit})"
        st.line_chart(chart_cols, **kwargs)
        return

    frame = pd.DataFrame(chart_cols)
    long = frame.melt("Time (UTC)", var_name="Series", value_name="Value")
    long = long.rename(columns={"Time (UTC)": "time"})
    chart = (
        alt.Chart(long)
        .mark_line()
        .encode(
            x=alt.X("time:T", title="Time (UTC)", scale=alt.Scale(type="utc")),
            y=alt.Y("Value:Q", title=f"{metric} ({unit})", scale=alt.Scale(zero=False)),
            color=alt.Color("Series:N", legend=alt.Legend(orient="bottom", title=None)),
            tooltip=[alt.Tooltip("time:T", title="Time (UTC)", format="%Y-%m-%d %H:%M:%S", timeUnit="utcyearmonthdatehoursminutesseconds"),
                     alt.Tooltip("Series:N"), alt.Tooltip("Value:Q", format=".3f")],
        )
        .properties(height=380)
        .interactive()
    )
    try:
        st.altair_chart(chart, width="stretch")  # streamlit >= 1.50
    except TypeError:
        st.altair_chart(chart, use_container_width=True)


@st.cache_resource
def _get_forecast_models() -> dict[str, Any]:
    return forecast.load_models()


def _collector_config_path() -> Path:
    name = os.environ.get("COLLECTOR_CONFIG", "").strip() or "config/simulation_24h.json"
    return Path(__file__).resolve().parent / name


def _render_forecast_chart(rows: list[dict[str, Any]], metric: str, unit: str) -> None:
    try:
        import altair as alt
        import pandas as pd
    except ImportError:
        st.table(rows)
        return

    chart = (
        alt.Chart(pd.DataFrame(rows))
        .mark_line(point=True)
        .encode(
            x=alt.X("time:T", title="Time (UTC)", scale=alt.Scale(type="utc")),
            y=alt.Y("Value:Q", title=f"{metric} ({unit})", scale=alt.Scale(zero=False)),
            color=alt.Color("Series:N", legend=alt.Legend(orient="bottom", title=None)),
            strokeDash=alt.StrokeDash(
                "Series:N",
                scale=alt.Scale(domain=["Recent (model input)", "Forecast"], range=[[1, 0], [6, 4]]),
                legend=None,
            ),
            tooltip=[alt.Tooltip("Series:N"), alt.Tooltip("Value:Q", format=".3f")],
        )
        .properties(height=300)
    )
    try:
        st.altair_chart(chart, width="stretch")  # streamlit >= 1.50
    except TypeError:
        st.altair_chart(chart, use_container_width=True)


def _render_forecast(
    proxy: _CachedStoreProxy,
    series: dict[str, str],
    anchor: datetime,
    unit: str,
    scale: float,
    offset: float,
    state: dict[str, Any],
) -> None:
    """Predict from the readings that end at the latest one (any selected range)."""
    st.subheader("Forecast (neural network)")
    try:
        models = _get_forecast_models()
        time_scale = forecast.load_time_scale(_collector_config_path(), series)
        name = forecast.series_name(series)
        if name not in models:
            raise forecast.ForecastUnavailable(f"No trained model for {name}.")
        model = models[name]
        span = timedelta(seconds=model["window"] * model["step_seconds"] / time_scale)
        points, warn, info = apply_store_fetch(
            state,
            f"forecast:{name}",
            lambda: proxy.get_readings(
                None, series, anchor - span, anchor + timedelta(milliseconds=1), limit=100_000
            ),
        )
        if warn:
            st.warning(warn)
        if info:
            st.info(info)
        if points is None:
            return
        result = forecast.make_forecast(models, series, points, anchor, time_scale)
    except forecast.ForecastUnavailable as exc:
        st.info(f"Forecast unavailable: {exc}")
        return

    def _row(point: dict[str, Any], label: str) -> dict[str, Any]:
        return {"time": point["time"], "Value": point["value"] * scale + offset, "Series": label}

    rows = [_row(p, "Recent (model input)") for p in result["history"]]
    # Start the dashed line at the last observed step so the two lines connect.
    rows.append(_row(result["history"][-1], "Forecast"))
    rows += [_row(p, "Forecast") for p in result["forecast"]]

    last = result["forecast"][-1]
    error = result["test_mae"]["3h"] * scale
    ahead = (last["time"] - anchor).total_seconds()
    st.write(
        f"Expected at {last['time'].strftime('%H:%M:%S UTC')}: "
        f"**{format_number(last['value'] * scale + offset, 2, unit)}**"
    )
    _render_forecast_chart(rows, series["metric"], unit)
    st.caption(
        f"From the reading at {anchor.strftime('%Y-%m-%d %H:%M:%S UTC')}, about {ahead:.0f} s ahead "
        f"(time_scale {time_scale:g}). Mean error 3 model-hours ahead on synthetic test data: "
        f"{format_number(error, 2, unit)}. Trained only on generated data."
    )


def _render_live_body(
    backend_name: str,
    db_path: str,
    selected_entry: dict[str, Any] | None,
    range_choice: str,
    custom_start: datetime | None,
    custom_end: datetime | None,
    scale: float,
    offset: float,
    moving_average_samples: int | None,
    show_trend: bool,
    expected_interval: float,
    refresh_seconds: int,
    stale_after_seconds: float,
    series_list: list[dict[str, Any]],
    show_forecast: bool = True,
) -> None:
    now_raw = datetime.now(timezone.utc)
    now_bucket = round_down_to_interval(now_raw, refresh_seconds)
    state: dict[str, Any] = st.session_state.setdefault("last_good", {})

    health, health_warn, health_info = apply_store_fetch(
        state,
        "health",
        lambda: _cached_get_health(backend_name, db_path, now_bucket),
    )
    if health_warn:
        st.warning(health_warn)
    if health_info:
        st.info(health_info)
    _render_health_banner(health, now_raw, stale_after_seconds)

    if not selected_entry:
        st.info("Waiting for sensor series to appear in the database.")
        return

    series = {
        "room": selected_entry["room"],
        "sensor_id": selected_entry["sensor_id"],
        "metric": selected_entry["metric"],
    }
    unit = selected_entry.get("unit", "")

    if range_choice == "Custom":
        if custom_start is None or custom_end is None or custom_start >= custom_end:
            st.error("Invalid custom range: start time must be strictly before end time.")
            return
        start, end = custom_start, custom_end
    else:
        start, end = range_for_choice(range_choice, now_bucket)

    proxy = _CachedStoreProxy(backend_name, db_path, now_bucket)
    bundle = load_series_view(
        proxy,
        None,
        series,
        start,
        end,
        scale=scale,
        offset=offset,
        expected_interval_seconds=expected_interval,
        state=state,
        max_points=1000,
    )

    for msg in bundle["warnings"]:
        st.warning(msg)
    for msg in bundle["infos"]:
        st.info(msg)

    view = bundle["view"]
    if view is None:
        return

    latest = view["latest"]
    summary = view["summary"]
    points = view["readings"]
    quality = view["quality"]
    bucket = bundle["bucket"]

    latest_val = latest["value"] if latest else None
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Latest value", format_number(latest_val, 2, unit))
    col2.metric("Mean", format_number(summary["mean"], 2, unit))
    min_str = format_number(summary["minimum"], 2)
    max_str = format_number(summary["maximum"], 2)
    col3.metric("Min / Max", f"{min_str} / {max_str} {unit}".strip())
    col4.metric("Count", str(summary["count"]))
    slope_unit = f"{unit}/min" if unit else "/min"
    col5.metric("Trend slope", format_number(summary["slope_per_minute"], 4, slope_unit))

    st.subheader(f"{series['room']} / {series['sensor_id']} — {series['metric']} ({unit})")
    st.caption(
        f"Range: {start.strftime('%Y-%m-%d %H:%M UTC')} to {end.strftime('%Y-%m-%d %H:%M UTC')} "
        f"| Bucket: `{bucket}` | Points shown: {len(points)}"
    )

    chart_cols = build_chart_columns(points, moving_average_samples, show_trend)
    if points:
        _render_line_chart(chart_cols, series["metric"], unit)
    else:
        st.info("No readings in the selected time range.")

    if show_forecast and latest:
        _render_forecast(proxy, series, latest["time"], unit, scale, offset, state)

    csv_text = points_to_csv(series, unit, points)
    st.download_button(
        label="Download CSV",
        data=csv_text,
        file_name=f"{series['room']}_{series['sensor_id']}_{series['metric']}.csv",
        mime="text/csv",
    )

    with st.expander("Data quality"):
        q1, q2, q3, q4 = st.columns(4)
        q1.metric("Expected readings", str(quality["expected_count"]))
        q2.metric("Actual readings", str(quality["actual_count"]))
        cov_pct = quality["coverage"] * 100.0 if quality["coverage"] is not None else None
        q3.metric("Coverage", format_number(cov_pct, 2, "%"))
        q4.metric("Duplicates", str(quality["duplicates"]))

        gaps = quality["gaps"]
        if gaps:
            st.write(f"Detected gaps ({len(gaps)}):")
            st.table(
                [
                    {
                        "From (UTC)": g["from"].isoformat(),
                        "To (UTC)": g["to"].isoformat(),
                        "Missing approx": g["missing_approx"],
                    }
                    for g in gaps
                ]
            )
        else:
            st.write("No significant gaps detected.")

    with st.expander("All series overview"):
        st.table(
            [
                {
                    "Room": item["room"],
                    "Sensor": item["sensor_id"],
                    "Metric": item["metric"],
                    "Unit": item["unit"],
                    "Count": item["count"],
                    "First (UTC)": item["first_time"].isoformat(),
                    "Last (UTC)": item["last_time"].isoformat(),
                }
                for item in series_list
            ]
        )


def main() -> None:
    st.set_page_config(page_title="Room Sensors Dashboard", layout="wide")
    st.title("Room Sensors Monitoring")

    backend_name, db_path, default_refresh_seconds, stale_after_seconds = _env_settings()
    state: dict[str, Any] = st.session_state.setdefault("last_good", {})

    try:
        _load_backend(backend_name)
    except (ImportError, ValueError) as exc:
        st.error(
            f"Store backend '{backend_name}' is unavailable ({exc}). "
            "Set STORE_BACKEND=mock to run with the in-memory mock store."
        )
        return

    series_list, series_warn, series_info = apply_store_fetch(
        state,
        "series_list",
        lambda: _cached_list_series(backend_name, db_path),
    )
    if series_warn:
        st.warning(series_warn)
    if series_info:
        st.info(series_info)
    series_list = series_list or []

    with st.sidebar:
        st.header("Controls")
        st.caption(f"Backend: `{backend_name}`")

        selected_entry: dict[str, Any] | None = None
        if series_list:
            labels = [
                f"{s['room']} / {s['sensor_id']} / {s['metric']} ({s['unit']})"
                for s in series_list
            ]
            selected_idx = st.selectbox(
                "Series",
                options=list(range(len(labels))),
                format_func=lambda idx: labels[idx],
            )
            selected_entry = series_list[selected_idx]
        else:
            st.info("No series found yet.")

        range_choice = st.selectbox(
            "Time range",
            options=[*RANGE_CHOICES.keys(), "Custom"],
            index=0,
        )

        custom_start: datetime | None = None
        custom_end: datetime | None = None
        if range_choice == "Custom":
            now_utc = datetime.now(timezone.utc).replace(second=0, microsecond=0)
            default_start = now_utc - timedelta(hours=1)
            start_date = st.date_input("Start date (UTC)", value=default_start.date())
            start_time = st.time_input("Start time (UTC)", value=default_start.time())
            end_date = st.date_input("End date (UTC)", value=now_utc.date())
            end_time = st.time_input("End time (UTC)", value=now_utc.time())
            custom_start = datetime.combine(start_date, start_time, tzinfo=timezone.utc)
            custom_end = datetime.combine(end_date, end_time, tzinfo=timezone.utc)

        st.divider()
        st.subheader("Calibration")
        scale = float(st.number_input("Scale", min_value=0.0001, value=1.0, step=0.1, format="%.4f"))
        offset = float(st.number_input("Offset", value=0.0, step=0.1, format="%.4f"))

        st.divider()
        st.subheader("Overlays & Quality")
        use_ma = st.checkbox("Moving average", value=False)
        ma_samples: int | None = None
        if use_ma:
            ma_samples = int(st.number_input("Moving average samples", min_value=2, value=10, step=1))
        show_trend = st.checkbox("Show linear trend", value=False)
        show_forecast = st.checkbox("Show forecast", value=True)
        expected_interval = float(
            st.number_input("Expected interval (s)", min_value=0.1, value=5.0, step=1.0)
        )

        st.divider()
        st.subheader("Refresh")
        refresh_seconds = int(
            st.number_input(
                "Refresh interval (s)",
                min_value=1,
                value=default_refresh_seconds,
                step=1,
            )
        )
        if "paused" not in st.session_state:
            st.session_state["paused"] = False
        pause_label = "Resume auto-refresh" if st.session_state["paused"] else "Pause auto-refresh"
        if st.button(pause_label):
            st.session_state["paused"] = not st.session_state["paused"]
            st.rerun()

    run_every = None if st.session_state.get("paused", False) else refresh_seconds

    def _render_fragment() -> None:
        _render_live_body(
            backend_name=backend_name,
            db_path=db_path,
            selected_entry=selected_entry,
            range_choice=range_choice,
            custom_start=custom_start,
            custom_end=custom_end,
            scale=scale,
            offset=offset,
            moving_average_samples=ma_samples,
            show_trend=show_trend,
            expected_interval=expected_interval,
            refresh_seconds=refresh_seconds,
            stale_after_seconds=stale_after_seconds,
            series_list=series_list,
            show_forecast=show_forecast,
        )

    if hasattr(st, "fragment"):
        st.fragment(run_every=run_every)(_render_fragment)()
    else:
        _render_fragment()


if __name__ == "__main__":
    main()
