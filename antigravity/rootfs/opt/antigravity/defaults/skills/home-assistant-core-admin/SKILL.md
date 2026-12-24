---
name: home-assistant-core-admin
description: >-
  Administer Home Assistant Core and Supervisor inside the Antigravity container using the
  Core REST API, Supervisor API, and Core WebSocket API (`scripts/ha_ws.py`) for YAML checks,
  Jinja2 template validation, domain reloads, registries, Lovelace dashboards, and traces.
---

# Home Assistant Core & Supervisor Administration

Use the container's `$SUPERVISOR_TOKEN` against `http://supervisor/...` (REST / Supervisor) and `ws://supervisor/core/websocket` (`scripts/ha_ws.py`) rather than editing `/config/.storage/*` by hand or asking the user to click through the UI.

---

## 1. Core REST API (`http://supervisor/core/api`)

All requests require `-H "Authorization: Bearer ${SUPERVISOR_TOKEN}"`.

- **Validate YAML configuration (always run after editing YAML)**:
  ```bash
  curl -fsS -X POST -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
    http://supervisor/core/api/config/core/check_config | jq
  ```
- **Evaluate Jinja2 templates safely** (`check_config` does NOT validate Jinja filters, tests, or runtime branches):
  ```bash
  curl -fsS -X POST -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
    -H "Content-Type: application/json" \
    -d '{"template":"{{ states(\"sun.sun\") }}"}' \
    http://supervisor/core/api/template
  ```
- **Inspect states & services**:
  - Single state: `GET http://supervisor/core/api/states/<entity_id>`
  - All states / error log: `GET http://supervisor/core/api/states` · `GET http://supervisor/core/api/error_log`
  - Service call: `POST http://supervisor/core/api/services/<domain>/<service>` with JSON body.

### Domain Reload Nuances (Prefer Reload Over Full Restart)
- **Supports `<domain>/reload`**: `automation`, `script`, `scene`, `template`, `rest`, `rest_command`, `input_boolean`, `input_number`, `input_select`, `input_text`, `input_datetime`, `input_button`, `group`, `person`, `zone`.
  ```bash
  curl -fsS -X POST -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
    http://supervisor/core/api/services/rest_command/reload
  ```
- **`logger` has no `reload` service**: Apply log levels dynamically via `POST /core/api/services/logger/set_level` (JSON body e.g. `{"homeassistant.components.rest_command": "debug"}`).
- **Requires full Core restart (`POST /core/api/services/homeassistant/restart` or `ha core restart`)**: `system_log`, new integrations, `http:` / `recorder:` schema changes, or `.py` edits inside `/config/custom_components/`.

---

## 2. Supervisor Apps & Host API (`http://supervisor`)

- **List installed Apps**: `GET http://supervisor/addons`
- **Inspect this Antigravity App's own metadata** (including internal Docker `hostname`): `GET http://supervisor/addons/self/info`
- **Start / Restart an App**: `POST http://supervisor/addons/<slug>/start` · `POST http://supervisor/addons/<slug>/restart`
- **Read App or Core logs**:
  - `GET http://supervisor/addons/<slug>/logs` (`Accept: text/plain`)
  - `GET http://supervisor/core/logs` (or `ha core logs`)

---

## 3. Core WebSocket API (`scripts/ha_ws.py`)

Use [ha_ws.py](./scripts/ha_ws.py) (zero-dependency Python stdlib WebSocket client connecting to `ws://supervisor/core/websocket` with `$SUPERVISOR_TOKEN`):

```bash
HA_WS="$HOME/.gemini/config/skills/home-assistant-core-admin/scripts/ha_ws.py"

# Registries (entity, device, area, floor, label, config entries)
"$HA_WS" config/entity_registry/list
"$HA_WS" config/entity_registry/get '{"entity_id": "sensor.example"}'
"$HA_WS" config/entity_registry/update '{"entity_id": "sensor.example", "name": "New Name"}'
"$HA_WS" config/device_registry/list
"$HA_WS" config/area_registry/list
"$HA_WS" config/floor_registry/list
"$HA_WS" config/label_registry/list
"$HA_WS" config_entries/get

# Automation & script traces
"$HA_WS" trace/list '{"domain": "automation"}'
"$HA_WS" trace/get '{"domain": "automation", "item_id": "<automation_id>", "run_id": "<run_id>"}'

# Lovelace dashboards (inspect & save)
"$HA_WS" lovelace/dashboards/list
"$HA_WS" lovelace/config '{"url_path": null}'
printf '%s' '{"type":"lovelace/config/save","url_path":null,"config":{...}}' | "$HA_WS" --stdin
```

---

## 4. Safety Checklist Before Removing Stale Entities

Never delete an entity solely because a dashboard card or user prompt mentioned it might be unused:
1. Check current state via `GET /core/api/states/<entity_id>` (or `config/entity_registry/get`): confirm it is genuinely `unavailable` or orphaned (`disabled_by` / missing config entry).
2. Search `/config` YAML (`rg -F "<entity_id>" /config/*.yaml /config/automations.yaml /config/packages/ 2>/dev/null || true`) for references in automations, scripts, templates, or helpers.
3. Inspect Lovelace dashboard configs (`lovelace/dashboards/list` → `lovelace/config`) for cards referencing `<entity_id>`.
4. Remove clean orphans via WebSocket (`"$HA_WS" config/entity_registry/remove '{"entity_id": "<entity_id>"}'`), never by editing `/config/.storage/core.entity_registry` while Core is running.

---

## 5. Debugging Gotchas

- **`/media/local/` checks return `404` via Supervisor:** `http://supervisor/core/media/local/<file>` is not proxied (Supervisor only proxies `/api/...`). To inspect HTTP status or `Content-Type` headers on `/media/local/` from an add-on container, query your configured Core URL and port (e.g., `http://homeassistant:8123/media/local/<file>`, or `https://...` with certificate verification preserved when `ssl_certificate` is configured) with a long-lived access token (`Authorization: Bearer <ha_llat>`).
- **Inspect `shell_command` output directly:** Call `POST http://supervisor/core/api/services/shell_command/<name>?return_response` to read `stdout`, `stderr`, and `returncode` during debugging (e.g., verifying `/usr/bin/ffmpeg` or diagnosing media conversion failures).
- **Traces require the YAML `id`, not `entity_id`:** `trace/list` accepts `domain` alone (`item_id` is optional to list all traces in a domain), but when filtering `trace/list` or calling `trace/get` you must pass the automation's YAML `id` / `unique_id` (`capabilities.id`), not its slugified `entity_id` (`trace/list` silently returns `[]`, while `trace/get` returns a not-found error).
- **Persistent notifications are not in `states`:** Modern Home Assistant does not expose `persistent_notification.*` entities via `GET /core/api/states`; track active two-way alert state with an `input_boolean` helper instead.
