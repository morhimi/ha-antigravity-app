---
name: home-assistant-recorder-optimization
description: >-
  Audit and optimize Home Assistant's SQLite Recorder database (`/config/home-assistant_v2.db`)
  read-only, run safe live `recorder.purge` / `recorder.purge_entities` maintenance, and fix
  corrupted long-term statistics spikes without losing Energy Dashboard history.
---

# Home Assistant Recorder Audit & Optimization

Always inspect the live SQLite database **read-only** (`file:/config/home-assistant_v2.db?mode=ro`) to avoid write locks or corruption while Home Assistant Core is running.

---

## 1. Read-Only SQLite Audits (`/config/home-assistant_v2.db`)

Run queries via Python `sqlite3.connect("file:/config/home-assistant_v2.db?mode=ro", uri=True)` (or `sqlite3 -readonly /config/home-assistant_v2.db`):

```python
python3 - <<'PY'
import os, sqlite3

db_path = "/config/home-assistant_v2.db"
print(f"DB size: {os.path.getsize(db_path) / (1024 * 1024):.1f} MiB")

conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
print("\nTop 20 high-churn entities (states):")
for entity_id, cnt in conn.execute("""
    SELECT sm.entity_id, COUNT(*) AS cnt
    FROM states s
    JOIN states_meta sm ON s.metadata_id = sm.metadata_id
    GROUP BY sm.entity_id
    ORDER BY cnt DESC
    LIMIT 20
"""):
    print(f"  {cnt:8d}  {entity_id}")

print("\nTop 15 largest shared state_attributes payloads:")
for entity_id, rows, max_bytes in conn.execute("""
    SELECT sm.entity_id, COUNT(*) AS rows, MAX(LENGTH(sa.shared_attrs)) AS max_bytes
    FROM states s
    JOIN states_meta sm ON s.metadata_id = sm.metadata_id
    JOIN state_attributes sa ON s.attributes_id = sa.attributes_id
    GROUP BY sm.entity_id
    ORDER BY max_bytes DESC
    LIMIT 15
"""):
    print(f"  max={max_bytes:6d}B  rows={rows:7d}  {entity_id}")

print("\nTop 15 event types:")
for event_type, cnt in conn.execute("""
    SELECT et.event_type, COUNT(*) AS cnt
    FROM events e
    JOIN event_types et ON e.event_type_id = et.event_type_id
    GROUP BY et.event_type
    ORDER BY cnt DESC
    LIMIT 15
"""):
    print(f"  {cnt:8d}  {event_type}")
conn.close()
PY
```

---

## 2. Tuning `recorder:` Exclusions Safely

Before excluding noisy entities in `/config/configuration.yaml`:
- Keep `state_class` energy/utility/temperature sensors required by the **Energy Dashboard** and **long-term statistics** (`statistics` / `statistics_short_term`) unexcluded.
- Prefer targeted exclusions for high-churn diagnostics (RSSI, uptime, timestamps, bloated JSON attributes) rather than broad domain exclusions that break history automations:
  ```yaml
  recorder:
    purge_keep_days: 10
    commit_interval: 5
    exclude:
      entity_globs:
        - sensor.*_uptime
        - sensor.*_last_seen
      entities:
        - sensor.noisy_diagnostic_example
  ```
- Validate with `POST /core/api/config/core/check_config`; changing `recorder:` config requires a Core restart (`ha core restart`).

---

## 3. Safe Zero-Downtime Purging & Repacking

Use Core service calls so SQLite WAL/transactions stay under Core's exclusive control:

- **Purge old history & reclaim disk space (`repack: true`)**:
  ```bash
  curl -fsS -X POST -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"keep_days": 10, "repack": true, "apply_filter": true}' \
    http://supervisor/core/api/services/recorder/purge
  ```
- **Purge specific newly excluded entities**:
  ```bash
  curl -fsS -X POST -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"entity_id": ["sensor.noisy_diagnostic_example"], "keep_days": 0}' \
    http://supervisor/core/api/services/recorder/purge_entities
  ```

---

## 4. Fix Corrupted Long-Term Statistics Spikes (Energy Dashboard Safe)

Never edit `statistics` / `statistics_short_term` rows directly in SQLite while Core is running. Instead, locate the exact spike timestamp read-only and adjust it through Core WebSocket `recorder/adjust_sum_statistics` (`scripts/ha_ws.py` from `home-assistant-core-admin`):

1. **Find the exact `statistic_id`, UTC `start_time`, and spike delta read-only**:
   ```python
   python3 - <<'PY'
   import datetime as dt, sqlite3

   STAT_ID = "sensor.your_energy_meter"
   conn = sqlite3.connect("file:/config/home-assistant_v2.db?mode=ro", uri=True)
   rows = conn.execute("""
       SELECT s.start_ts, s.state, s.sum, m.unit_of_measurement
       FROM statistics s
       JOIN statistics_meta m ON s.metadata_id = m.id
       WHERE m.statistic_id = ?
       ORDER BY s.start_ts DESC
       LIMIT 24
   """, (STAT_ID,)).fetchall()
   for start_ts, state, total_sum, unit in rows:
       iso = dt.datetime.fromtimestamp(start_ts, dt.UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")
       print(f"{iso}  state={state}  sum={total_sum} {unit}")
   conn.close()
   PY
   ```
2. **Apply the compensating `adjustment`** (e.g., negative value matching the spurious positive spike) over WebSocket:
   ```bash
   HA_WS="$HOME/.gemini/config/skills/home-assistant-core-admin/scripts/ha_ws.py"
   "$HA_WS" recorder/adjust_sum_statistics '{
     "statistic_id": "sensor.your_energy_meter",
     "start_time": "2026-12-01T14:00:00+00:00",
     "adjustment": -125.4,
     "adjustment_unit_of_measurement": "kWh"
   }'
   ```
   Home Assistant propagates the offset across subsequent hourly/short-term statistics without losing historical Energy Dashboard totals.
