---
name: home-assistant-antigravity-api
description: >-
  Integrate Home Assistant automations and sensors with the local Antigravity REST API
  daemon (`agy-api` on port 8120): dynamic hostname discovery, canonical `rest_command`
  YAML payload, timeout/ephemeral tuning, quota sensors, maintenance endpoints, and
  cross-platform iOS/Android camera and doorbell AI notification patterns.
---

# Integrating Home Assistant with the Local Antigravity REST API (`agy-api`)

Use this skill when setting up `rest_command`, `rest:` sensors, quota alerts, or automation calls against the Antigravity app's local HTTP REST daemon on internal port `8120`.

---

## 1. Discover the Internal Docker URL Dynamically

Home Assistant Core connects to the App over the internal Docker network (port `8120/tcp` is disabled on the host LAN by default via `null`). Do **not** hardcode another installation's repository hash slug — query Supervisor for your exact hostname:

```bash
AGY_HOST="$(curl -fsS -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
  http://supervisor/addons/self/info | jq -r '.data.hostname')"
echo "http://${AGY_HOST}:8120"
```

Verify liveness from inside the container (`http://127.0.0.1:8120/health`) or from Home Assistant Core (`http://<hostname>:8120/health`).

---

## 2. Canonical `rest_command` Configuration (`POST /api/generate`)

Replace `<AGY_HOSTNAME>` with `.data.hostname` from step 1:

```yaml
rest_command:
  antigravity_generate:
    url: "http://<AGY_HOSTNAME>:8120/api/generate"
    method: POST
    content_type: "application/json"
    timeout: 130
    payload: >-
      {{
        {
          "prompt": prompt,
          "files": files | default([]),
          "model": model | default('gemini-helium-low'),
          "timeout": (timeout | default(120) | int)
        }
        | combine({"effort": effort} if effort is defined else {})
        | combine({"json_schema": json_schema} if json_schema is defined else {})
        | combine({"conversation_id": conversation_id} if conversation_id is defined else {})
        | combine({"ephemeral": (ephemeral | bool)} if ephemeral is defined else {})
        | combine({"disable_slash_commands": (disable_slash_commands | bool)} if disable_slash_commands is defined else {})
        | combine({"read_only": (read_only | bool)} if read_only is defined else {})
        | combine({"async": (async | bool)} if async is defined else {})
        | combine({"event_type": event_type} if event_type is defined else {})
        | combine({"request_id": request_id} if request_id is defined else {})
        | combine({"metadata": metadata} if metadata is defined else {})
        | tojson
      }}
```

---

## 3. Best Practices for Automations

- **Keep stateless calls ephemeral (`ephemeral: true`)**: Single-shot calls default to `ephemeral: true` so frequent motion/camera triggers clean up conversation databases/summaries and never crowd out interactive Remote Control history (the CLI prunes past ~500 conversations). Pass `"ephemeral": false` (and reuse `"conversation_id"`) only when you want multi-turn continuity.
- **Set HA `rest_command` `timeout` >= `api_timeout + 10`s**: `agy-api` passes `--print-timeout <timeout>s` and enforces a `timeout + 5`s hard-kill backstop. Setting HA's `timeout` to at least `api_timeout + 10` prevents HA from aborting the HTTP connection before `agy-api` cleans up and returns JSON. For long video/analysis jobs, use `"async": true` + `"event_type"` (`202 Accepted` immediately; HA receives an event on completion).
- **Keep `disable_slash_commands` enabled (`true` default)**: Leave `"disable_slash_commands": true` whenever prompts contain dynamic states, user input, or `/media/...` paths so text cannot accidentally expand slash commands or skills.
- **Leave file analysis read-only (`read_only`)**: Calls with `"files"` default to `"read_only": true`, so text inside an image or document cannot make `agy` run commands, write files, open URLs, or call MCP tools. Pass `"read_only": false` only when the call must act on what it sees. Text-only calls follow the app's `permission_mode`. A call that could not answer without a missing permission returns `403` and names it.
- **Send the API token when one is configured**: If the app's `api_token` option is set, add `headers:` with `authorization: !secret <name>` (value `Bearer <token>`) to the `rest_command` and to `rest:` sensors polling `/api/usage`. `/health` needs no token.
- **Multimodal media**: Pass `/media/...` paths inside `"files": [...]` — `agy-api` automatically adds `--add-dir /media` and native vision framing.

---

## 4. Health & Account Quota Sensors (`/health`, `/api/usage`)

Add to `/config/configuration.yaml` (replacing `<AGY_HOSTNAME>` with `.data.hostname`):

```yaml
rest:
  - resource: "http://<AGY_HOSTNAME>:8120/health"
    scan_interval: 300
    binary_sensor:
      - name: "Antigravity Authenticated"
        unique_id: antigravity_authenticated
        value_template: "{{ value_json.authenticated | default(false) }}"
        device_class: connectivity
    sensor:
      - name: "Antigravity GitHub Auth"
        unique_id: antigravity_github_auth
        value_template: "{{ value_json.github_auth | default('unconfigured') }}"
        json_attributes:
          - status
          - default_model
          - agy_version

  - resource: "http://<AGY_HOSTNAME>:8120/api/usage"
    scan_interval: 300
    sensor:
      - name: "Antigravity Gemini 5h Quota"
        unique_id: antigravity_gemini_5h_quota
        value_template: "{{ value_json.buckets['gemini-5h'].remaining_percent | default(0) }}"
        unit_of_measurement: "%"
        json_attributes_path: "$.buckets['gemini-5h']"
        json_attributes:
          - reset_time
          - description
      - name: "Antigravity Gemini Weekly Quota"
        unique_id: antigravity_gemini_weekly_quota
        value_template: "{{ value_json.buckets['gemini-weekly'].remaining_percent | default(0) }}"
        unit_of_measurement: "%"
        json_attributes_path: "$.buckets['gemini-weekly']"
        json_attributes:
          - reset_time
          - description
      - name: "Antigravity Claude/GPT 5h Quota"
        unique_id: antigravity_3p_5h_quota
        value_template: "{{ value_json.buckets['3p-5h'].remaining_percent | default(0) }}"
        unit_of_measurement: "%"
        json_attributes_path: "$.buckets['3p-5h']"
        json_attributes:
          - reset_time
      - name: "Antigravity Claude/GPT Weekly Quota"
        unique_id: antigravity_3p_weekly_quota
        value_template: "{{ value_json.buckets['3p-weekly'].remaining_percent | default(0) }}"
        unit_of_measurement: "%"
        json_attributes_path: "$.buckets['3p-weekly']"
        json_attributes:
          - reset_time
```

### Low-Quota Alert Automation Pattern

```yaml
automation:
  - alias: "Antigravity Low Quota Alert"
    trigger:
      - trigger: numeric_state
        entity_id: sensor.antigravity_gemini_5h_quota
        below: 15
    action:
      - action: persistent_notification.create
        data:
          notification_id: antigravity_low_quota
          title: "Antigravity Quota Low"
          message: >-
            Gemini 5-hour quota is at
            {{ states('sensor.antigravity_gemini_5h_quota') }}%
            (resets: {{ state_attr('sensor.antigravity_gemini_5h_quota', 'reset_time') }}).
```

---

## 5. Maintenance Endpoints

- **Compact idle saved conversations**:
  ```bash
  curl -fsS -X POST -H "Content-Type: application/json" \
    -d '{"dry_run": false}' http://127.0.0.1:8120/api/conversations/compact | jq
  ```
- **Prune orphaned ghost summaries & annotations**:
  ```bash
  curl -fsS -X POST http://127.0.0.1:8120/api/cleanup-orphans | jq
  ```
- **Force immediate quota cache bypass**: `GET http://127.0.0.1:8120/api/usage?refresh=true`

---

## 6. Cross-Platform Camera & Doorbell AI Notifications (iOS & Android)

When wiring `rest_command.antigravity_generate` to doorbell or security camera notifications, follow [references/camera-notifications.md](./references/camera-notifications.md) for the complete gotchas and copy-pasteable `shell_command`, `scripts.yaml`, and `automations.yaml` snippets:

- **Split notification payloads by OS** (never combine `image:` and `attachment:` in one call): iOS `attachment:` hides `image:` on failure, while Android ignores `attachment:` and `video:` cannot play MP4 inline (prefer `image:` with JPG or optional GIF).
- **iOS MP4 playback:** Remux `camera.record` output from fragmented MP4 (`fMP4`) to progressive MP4 with `/usr/bin/ffmpeg -c copy -movflags +faststart`, and **omit `content-type: mp4`** inside `attachment:`.
- **Android motion preview:** Generate a compact looping GIF (`6s`, `480px`, `6 fps`, `max_colors=96`) **only after AI filtering passes**, check `returncode == 0` with JPG fallback, and include `*.gif` in `/media` retention cleanup.
- **Prevent `camera.record` hangs:** Offload `camera.record` + remux into a `mode: parallel` helper script triggered via `script.turn_on`, wait with `wait_for_trigger` (`timeout: "00:00:30"`), and fall back to snapshot-only inference on timeout.
