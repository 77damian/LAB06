# 24-Hour Data Collection Report (Task H3)

## 1. Experiment Parameters
- Collection window (UTC): `<start_iso>` – `<end_iso>` (`time_scale = 1`).
- Data source: `sensors_backup.db` (exported from the `dbdata` volume).
- Channel configuration: `<list rooms, sensor_id values, metrics, and intervals>`.

## 2. Data Quality (`store.get_quality`)
| Series (`room`, `sensor_id`, `metric`) | Interval [s] | Expected | Actual | Coverage (`coverage`) | Gaps count (`gaps`) | Duplicates |
| :------------------------------------- | :----------: | :------: | :----: | :-------------------: | :-----------------: | :--------: |
| `<fill in>`                            |    `<s.>`    |  `<N>`   | `<N>`  |      `<0.xxxx>`       |        `<k>`        |   `<d>`    |

- **Detected gaps (`gaps`):** `<describe any gaps longer than 3 * interval, e.g., container restart or no gaps>`.

## 3. Observations from Daily Curves
- **Temperature:** Clear daily cycle with a minimum in early morning hours (around `03:00` UTC) and a maximum in the afternoon (around `15:00` UTC), combined with slow drift and small noise.
- **Humidity:** Inverse movement relative to daily temperature changes (higher humidity when temperature is lower), staying within `[0, 100]%`.
- **Pressure:** Stable baseline with gentle variation and no `NaN`/`inf` values.

## 4. Conclusions
- `<brief summary of generator stability and completeness of the 24h dataset>`.
