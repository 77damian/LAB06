from datetime import datetime, timezone
from pathlib import Path
import matplotlib.pyplot as plt

from db import connect_readonly
import store


def analyze_24h(db_path: Path, out_dir: Path, intervals: dict[tuple[str, str, str], float]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = connect_readonly(db_path)
    try:
        series_list = store.list_series(conn)
        for item in series_list:
            series = {
                "room": item["room"],
                "sensor_id": item["sensor_id"],
                "metric": item["metric"],
            }
            key = (series["room"], series["sensor_id"], series["metric"])
            start = item["first_time"]
            end = item["last_time"]
            interval = intervals.get(key, 5.0)

            quality = store.get_quality(conn, series, start, end, interval)
            print(f"=== {key} ===")
            print(
                f"coverage={quality['coverage']}, "
                f"actual={quality['actual_count']}/{quality['expected_count']}, "
                f"duplicates={quality['duplicates']}, "
                f"gaps={len(quality['gaps'])}"
            )
            for gap in quality["gaps"]:
                print(f"  gap: {gap['from'].isoformat()} -> {gap['to'].isoformat()} (~{gap['missing_approx']} missing)")

            points = store.get_readings(conn, series, start, end, bucket="5m", limit=5000)
            if points:
                xs = [p["time"] for p in points]
                ys = [p["value"] for p in points]
                plt.figure(figsize=(10, 4))
                plt.plot(xs, ys, linewidth=1.5)
                plt.title(f"{key[0]} / {key[1]} — {key[2]} ({item['unit']}, 5m avg)")
                plt.xlabel("Time (UTC)")
                plt.ylabel(item["unit"])
                plt.tight_layout()
                fname = f"{key[0]}_{key[1]}_{key[2]}.png".replace("/", "_")
                plt.savefig(out_dir / fname, dpi=150)
                plt.close()
    finally:
        conn.close()


if __name__ == "__main__":
    analyze_24h(
        db_path=Path("sensors_backup.db"),
        out_dir=Path("report_output"),
        intervals={
            ("laboratory", "station-01", "temperature"): 5.0,
            ("laboratory", "station-01", "humidity"): 10.0,
            ("laboratory", "station-01", "pressure"): 30.0,
            ("office", "station-02", "temperature"): 10.0,
        },
    )
