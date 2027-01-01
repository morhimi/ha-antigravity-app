# Home Assistant App: Google Antigravity (Gemini AI)

This app runs the **Google Antigravity CLI (`agy`)** inside a persistent Debian 13 (`trixie` / `glibc`) environment supervised by Home Assistant.

---

## First-Time Setup & Authentication

1. Install and **Start** the **Google Antigravity (Gemini AI)** app.
2. Click **Open Web UI** (or select **Antigravity** from your Home Assistant sidebar).
3. On first launch, the Ingress web terminal prompts for one-time Google Account authentication:
   - Click **Open Google sign-in** in the bar at the bottom of the terminal and sign in with your Google Account.
   - Paste the authorization code into the box next to it and click **Send**. Pasting it into the terminal works too.
4. Once authenticated:
   - Your credentials are saved permanently in `/data/.gemini`.
   - Opening **Antigravity** from the sidebar displays your current Remote Control status and live account quota usage (5-hour and weekly remaining limits with reset countdowns).
   - The background `agy-remote` service automatically launches the `agy remote-control` daemon under your configured **Instance Name** (default: `home-assistant`).
   - Open [https://antigravity.google.com/](https://antigravity.google.com/) from any browser or mobile device to connect to your `home-assistant` instance remotely.

### Using the Web Terminal

- The terminal is one persistent `tmux` session shared by every browser tab. Closing the tab leaves a running agent alone, and reopening it brings you back to the same screen. Type `exit` to end the session; restarting the app ends it too.
- Whenever a Google sign-in link is on screen, including in `agy`'s own sign-in screen, the same bar appears with the complete link and a box for the code.
- To select text for copying, hold **Shift** (**Option** on a Mac) while dragging. `tmux` mouse mode is on so the wheel can scroll; set `set -g mouse off` in `/data/.tmux.conf` if you prefer plain selection.
- The terminal accepts connections only from Home Assistant Ingress. Ingress itself admits any signed-in Home Assistant user, not only administrators, so treat every account on your instance as trusted with a root shell in this app.

---

## Configuration Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `instance_name` | `"home-assistant"` | Machine name displayed in Antigravity Remote Control. |
| `permission_mode` | `"turbo"` | Default working/permission mode (`turbo`, `auto`, `default`, `request_review`) applied to Remote Control (`config.json`), the interactive CLI (`settings.json`), and REST API calls that are not `read_only`. |
| `remote_control` | `true` | Keep the `agy remote-control` daemon running in the background. |
| `auto_update_cli` | `true` | Automatically update the `/data/bin/agy` binary from upstream on startup and hourly via the release manifest, and automatically restart only the `agy remote-control` daemon whenever the binary on disk is upgraded (including background self-updates). When `false`, exports `AGY_CLI_DISABLE_AUTO_UPDATE=true` across container services (`agy >= 1.6.2`) so `agy`'s built-in updater stays disabled; `/data/bin/agy` still upgrades if a newer binary is baked into a new App image. |
| `workspace_dir` | `"/homeassistant"` | Default working directory (`/homeassistant` is also symlinked at `/config`). |
| `api_enabled` | `true` | Run the local HTTP REST API daemon (`agy-api`) on `api_port` for Home Assistant automations. |
| `api_port` | `8120` | Internal TCP port for the local REST API daemon (reachable by Home Assistant Core at `http://68eea963-antigravity:8120`; disabled on the host LAN by default under **Network**). |
| `api_token` | *(optional)* | Secret that REST API callers must send as `Authorization: Bearer <token>` on every route except `GET /health`. Recommended, because without it any other app on Home Assistant's internal network can call the API. |
| `default_model` | `"gemini-helium-low"` | Default model used by `/api/generate` when `model` is omitted in the request payload. |
| `default_timeout` | `120` | Default timeout (10–600 seconds) for `/api/generate` when `timeout` is omitted in the request payload. |
| `default_ephemeral` | `true` | Automatically clean up temporary conversation artifacts (`conversations/<id>.db*`, `brain/<id>/`, `annotations/<id>.pbtxt`, `conversation_summaries.db` rows, `jetbox_summaries_proto.pb`, and `agyhub_summaries_proto.pb`) after single-shot `/api/generate` calls when `conversation_id` is omitted. |
| `ha_mcp_enabled` | `true` | Automatically configure `~/.gemini/config/mcp_config.json` with the `home-assistant` MCP server when `ha_mcp_token` is provided (and remove it when `false`). |
| `ha_mcp_url` | `"http://homeassistant:8123/api/mcp"` | Home Assistant native MCP server endpoint. |
| `ha_mcp_token` | *(optional)* | Long-Lived Access Token from your Home Assistant user profile for `/api/mcp`. |
| `ssh_private_key` | *(optional)* | SSH private key for connecting to external hosts (e.g., OpenWrt APs). Accepts a file path (`/ssl/id_ed25519`), a Base64-encoded key (`base64 < ~/.ssh/id_ed25519 \| tr -d '\n'`), or a raw OpenSSH private key. If left blank, a persistent Ed25519 keypair is generated in `/data/.ssh/id_ed25519` and its public key is printed in the App startup log and Web UI banner. |
| `gemini_api_key` | *(optional)* | Optional `GEMINI_API_KEY` if authenticating with an API key instead of OAuth. |
| `github_token` | *(optional)* | Optional GitHub Personal Access Token validated against GitHub on boot and every 24h. When valid (or offline/unverified), exports `GH_TOKEN` / `GITHUB_TOKEN` across container services and configures the `gh` HTTPS `git` credential helper (`!/usr/bin/gh auth git-credential`). On HTTP `401` rejection (or `<=7d` expiry), raises a Home Assistant persistent notification and sidebar alert without exporting the broken token. Recommend using a repo-scoped Fine-Grained PAT. |
| `log_level` | `"info"` | App script log verbosity (`trace`, `debug`, `info`, `notice`, `warning`, `error`, `fatal`). |

---

## Local REST API for Automations (`agy-api`)

When `api_enabled: true`, the app runs a lightweight async HTTP REST daemon on port `8120` (internal Docker URL: `http://68eea963-antigravity:8120` — note the `68eea963` prefix is Home Assistant's hash of the repository URL, so forked or local installs use their own slug prefix; host LAN exposure is disabled by default via `8120/tcp: null` — **do not expose port `8120` to untrusted LANs or the internet**, especially without an `api_token`, as callers can run `agy` with the permissions of your `permission_mode`). Requests are queued with a concurrency cap of `2` active inferences, a `10s` HTTP read timeout, and a `1 MiB` (`1048576` bytes) max body size.

### Endpoints Overview

| Method & Path | Purpose | Key Query / Body Parameters |
| :--- | :--- | :--- |
| `GET /health` | Liveness, auth state, defaults & CLI version | None |
| `GET /api/usage` | Account quota usage (`agy usage --json`, 60s TTL cache) | `?refresh=true` to bypass cache |
| `POST /api/generate` | Run text or multimodal inference (`agy -p --output-format json`) | JSON object (see schema below) |
| `POST /api/v1/vision` | Alias for `POST /api/generate` | Same as `POST /api/generate` |
| `POST /api/conversations/compact` | Shrink idle saved conversations (`agy conversations compact --yes`) | Optional `dry_run`, `delete_backups`, `conversation_ids` (list of UUIDs) |
| `POST /api/cleanup-orphans` | Prune stale summaries/annotations/protobuf entries for deleted conversations | Empty body or `{}` |

### `POST /api/generate` Request Parameters

| Field | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | `string` *(required)* | — | Prompt text sent to `agy`. |
| `files` | `string[] \| string` | `[]` | File paths to analyze (e.g. `/media/doorbell/clip.mp4`, `.jpg`, `.png`, audio, PDF, or Office/OpenDocument docs & spreadsheets on `agy >= 1.6.1`); automatically passes `--add-dir /media` and a native multimodal directive. |
| `model` | `string` | `default_model` (`gemini-helium-low`) | Model ID from `agy models`. |
| `effort` | `string` | Derived from model suffix or `low` | Reasoning effort: `none`, `low`, `medium`, `high`, `xhigh`, or `max` (model-dependent). |
| `timeout` | `int` | `default_timeout` (`120`) | Positive integer timeout in seconds (passed as `--print-timeout`). For synchronous calls it includes time spent waiting for a free slot. |
| `json_schema` | `object \| string` | `null` | JSON Schema passed via `--json-schema`; parsed JSON returned in `structured`. |
| `conversation_id` | `string` | `null` | Existing conversation UUID to resume (`--conversation`); forces `ephemeral: false`. |
| `ephemeral` | `bool` | `default_ephemeral` (`true`) | Clean up temporary conversation files/SQLite/protobuf state after completion (ignored when `conversation_id` is set). |
| `disable_slash_commands` | `bool` | `true` | Pass `--disable-slash-commands` so prompts and `/media/...` paths never trigger slash-command or skill expansion. |
| `read_only` | `bool` | `true` with `files`, otherwise `false` | Only let `agy` read and answer: no commands, file writes, URLs, or MCP tools. |
| `async` | `bool` | `false` | Return `202 Accepted` immediately and fire a Home Assistant Core event on completion (automatically `true` when `event_type` is set). |
| `event_type` | `string` | `"agy_generate_complete"` | HA event name fired in async mode (`^[A-Za-z0-9_.-]{1,128}$`). |
| `request_id` | `string` | Random 32-hex UUID | Correlation ID echoed in the `202` response and async HA event payload. |
| `metadata` | `object` | `null` | Arbitrary JSON object echoed into the async HA event payload. |

### Response & Event JSON Shapes

- **`GET /health` (`200 OK`)**:
  `{"status": "ok", "service": "agy-api", "default_model": "...", "default_timeout": 120, "default_ephemeral": true, "authenticated": true, "github_auth": "valid", "agy_version": "..."}` (`github_auth`: `"valid" | "invalid" | "unverified" | "unconfigured"`)
- **`GET /api/usage` (`200 OK`)**:
  `{"status": "ok", "cached": false, "fetched_at": 1796000000, "summary": "...", "groups": [...], "buckets": {"gemini-5h": {"group": "...", "name": "...", "window": "5h", "remaining_fraction": 0.73, "remaining_percent": 73.0, "reset_time": "...", "description": "..."}}}`
- **`POST /api/generate` sync (`200 OK`)**:
  `{"status": "success", "response": "...", "model": "...", "duration_seconds": 3.42, "ephemeral": true, "structured": {...}, "conversation_id": "...", "denied": "...", "usage": {...}}` *(optional keys included when applicable)*
- **`POST /api/generate` async (`202 Accepted`)**:
  `{"status": "accepted", "async": true, "event_type": "agy_generate_complete", "request_id": "...", "model": "...", "ephemeral": true}`
  - **Async HA event payload (`event_type`)**: On success, merges the sync result dict with `"request_id"` (and `"metadata"` if provided). On failure, emits `{"status": "error", "request_id": "...", "model": "...", "message": "...", "metadata": {...}}`.
- **`POST /api/conversations/compact` (`200 OK`)**:
  `{"status": "ok", "dry_run": false, "delete_backups": false, "output": "..."}`
- **`POST /api/cleanup-orphans` (`200 OK`)**:
  `{"status": "ok", "orphaned_conversations": 0, "removed_rows": 0, "removed_annotations": 0, "removed_proto_entries": 0}`

### HTTP Status Codes

| Status | Meaning |
| :--- | :--- |
| `200 OK` | Request completed successfully. |
| `202 Accepted` | Async inference queued; completion will fire `event_type` in Home Assistant. |
| `400 Bad Request` | Malformed JSON, non-object payload, missing `prompt`, or invalid field (`model`, `effort`, `conversation_id`, `timeout`, `json_schema`, `ephemeral`, `disable_slash_commands`, `read_only`, `async`, `event_type`, `metadata`, `conversation_ids`). |
| `401 Unauthorized` | `api_token` is set and the `Authorization: Bearer` header is missing or wrong. |
| `403 Forbidden` | `agy` needed a permission that `permission_mode` or `read_only` does not grant, and produced no answer without it. `message` names the permission. |
| `404 Not Found` | Unknown route path or unknown `conversation_id`. |
| `408 Request Timeout` | Client timed out sending headers or request body (>10s). |
| `413 Payload Too Large` | Request body exceeded `1 MiB` (`1048576` bytes). |
| `500 Internal Server Error` | Unhandled CLI or server error (`{"status": "error", "message": "..."}`). |
| `504 Gateway Timeout` | `agy` inference exceeded `timeout` seconds, or no slot became free in that time. |

### Example `configuration.yaml` Setup

```yaml
rest_command:
  antigravity_generate:
    url: "http://68eea963-antigravity:8120/api/generate"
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

The clean model response is returned in `response_variable['content']['response']` alongside `model`, `duration_seconds`, `conversation_id`, and `usage`.

### Advanced REST API Features

- **Permissions (`read_only`, `permission_mode`)**: Calls with `files` are read-only by default, because an image or document can contain text aimed at the agent. `agy` can then read files but cannot run commands, write files, open URLs, or call MCP tools, and is denied `secrets.yaml`, `.storage`, the app's own options and MCP token, Google and GitHub logins, SSH keys, `/ssl`, and `/backup`. Pass `"read_only": false` to let such a call act, or `"read_only": true` to restrict a text-only call. All other calls follow `permission_mode`: `turbo` allows everything, while in the other modes anything that would need approval is denied. If `agy` cannot answer without it, the call returns `403` and names the missing permission; if it can, the call returns `200` with the reason in `denied`.
- **API Token (`api_token`)**: Set `api_token` in the app configuration to require it on every route except `GET /health` (`401` otherwise). Add the header to `rest_command`, and to any `rest:` sensor that polls `/api/usage`:

```yaml
    headers:
      authorization: !secret antigravity_api_authorization  # "Bearer <api_token>"
```

- **Structured JSON Outputs (`json_schema`)**: Pass `"json_schema": {"type": "object", "properties": {"person_detected": {"type": "boolean"}}, "required": ["person_detected"]}` in the payload to receive a parsed `"structured"` JSON object in `agy_res['content']['structured']`.
- **Conversation Continuity (`conversation_id`) & Ephemeral Calls (`ephemeral`)**: Single-shot requests default to `"ephemeral": true` (controlled by `default_ephemeral`), running native `agy conversations clean --yes <id>` (which also removes child subagents) plus cleanup of `conversations/<id>.db*`, `brain/<id>/`, `annotations/<id>.pbtxt`, SQLite summary rows, and protobuf summary cache entries (`jetbox_summaries_proto.pb`, `agyhub_summaries_proto.pb`) immediately after inference. Pass `"ephemeral": false` to persist a new conversation and receive its `"conversation_id"`, or pass `"conversation_id"` from a previous call to resume an ongoing session (`agy --conversation <id>`, returning HTTP `404 Not Found` if the ID does not exist).
- **Orphaned Ghost Summary Pruning (`POST /api/cleanup-orphans`)**: On container boot (before `agy-remote` starts) and on demand via `POST http://68eea963-antigravity:8120/api/cleanup-orphans`, `agy-api` prunes stale entries in `conversation_summaries.db`, `annotations/*.pbtxt`, `jetbox_summaries_proto.pb`, and `agyhub_summaries_proto.pb` whose `conversations/<id>.db` no longer exists.
- **Conversation Compaction (`POST /api/conversations/compact`)**: Shrinks idle saved conversations via `agy conversations compact --yes` to save storage (accepts optional `{"dry_run": true, "delete_backups": true, "conversation_ids": ["..."]}`).
- **Slash Command Protection & Graceful Timeouts (`disable_slash_commands`, `--print-timeout`)**: REST API calls pass `--disable-slash-commands` by default so automation prompts and `/media/...` paths never accidentally expand slash commands or skills (pass `"disable_slash_commands": false` to opt back in), and pass `--print-timeout <timeout>s` so `agy` can exit cleanly and flush its `conversation_id` for ephemeral cleanup before the hard subprocess kill backstop.
- **Non-Blocking Async Events (`async: true`)**: Pass `"async": true` and `"event_type": "agy_camera_done"` (plus optional `"request_id"` / `"metadata"`) to receive an immediate `202 Accepted` response and trigger an automation on the resulting Home Assistant event (`trigger: event`, `event_type: agy_camera_done`).
- **Quota Monitoring (`GET /api/usage`) & Auth Healthcheck (`GET /health`)**: Poll `http://68eea963-antigravity:8120/api/usage` (cached 60s; append `?refresh=true` to force refresh) and `/health` with Home Assistant REST sensors:

```yaml
rest:
  - resource: "http://68eea963-antigravity:8120/health"
    scan_interval: 300
    binary_sensor:
      - name: "Antigravity Authenticated"
        value_template: "{{ value_json.authenticated }}"
        device_class: connectivity
  - resource: "http://68eea963-antigravity:8120/api/usage"
    scan_interval: 300
    sensor:
      - name: "Antigravity Gemini 5h Quota Remaining"
        value_template: "{{ value_json.buckets['gemini-5h'].remaining_percent }}"
        unit_of_measurement: "%"
        json_attributes_path: "$.buckets['gemini-5h']"
        json_attributes:
          - reset_time
          - description
      - name: "Antigravity Gemini Weekly Quota Remaining"
        value_template: "{{ value_json.buckets['gemini-weekly'].remaining_percent }}"
        unit_of_measurement: "%"
```

---

## Persistence & Mapped Directories

All stateful data lives on `/data` and survives app restarts, container upgrades, and Home Assistant OS updates:

- `/data/bin/agy` (symlinked at `/usr/local/bin/agy`): Allows `agy` to self-update in-place without losing updates on container restart (excluded from Home Assistant backups via `backup_exclude: ["bin/*"]` since it is automatically restored on boot).
- `/data/.gemini` (symlinked at `/root/.gemini`): Stores OAuth tokens, `settings.json`, `mcp_config.json`, skills, rules, plugins, and conversation transcripts. On startup, generic Home Assistant defaults from `/opt/antigravity/defaults/` (`rules/home-assistant-environment.md`, `skills/home-assistant-core-admin/` with `scripts/ha_ws.py`, `skills/home-assistant-antigravity-api/` with `references/camera-notifications.md`, and `skills/home-assistant-recorder-optimization/`) are synced into `/data/.gemini/config/` via `agy-sync-defaults` using `.bundled-defaults.sha256` and `.bundled-defaults.base/`—unmodified files upgrade automatically, non-conflicting edits 3-way auto-merge, and conflicts are recorded in `.bundled-defaults.pending` (surfaced in the Ingress banner and managed with `agy-sync-defaults status|diff|ack`).
- `/data/.ssh` (symlinked at `/root/.ssh`): Stores SSH keys and `known_hosts` for managing external hosts/routers.
- `/data/.local` (symlinked at `/root/.local`): Preserves user-installed tools and Python packages (`~/.local/bin`).
- `/data/workspace` (symlinked at `/root/workspace`): Persistent general-purpose workspace directory inside `/root`.
- `/homeassistant` (also symlinked at `/config`): Your Home Assistant configuration directory (`rw`).
- `/share`, `/media`, `/backup`, `/local_apps`, `/app_configs`: Mounted for full system administration.

> **Important:** Container rebuilds during App updates reset everything outside `/data` and Home Assistant mapped volumes. Always keep project workspaces under `/homeassistant` or `/data/workspace` (`~/workspace`), not in ad-hoc `/root/<folder>` paths.

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| Connection refused to `:8120` from another LAN host | Port `8120/tcp` is internal-only by default (`null`) | Call `http://68eea963-antigravity:8120` from HA Core, or map `8120` under App **Configuration → Network** for LAN access. |
| `GET /health` returns `"authenticated": false` or `GET /api/usage` returns `500` (`not signed in`) | One-time Google OAuth sign-in has not been completed yet | Open **Antigravity** in the sidebar and complete the Google Account OAuth flow. |
| REST API calls return `401 Unauthorized` after setting `api_token` | The caller does not send the token | Add the `authorization` header (`Bearer <api_token>`) to `rest_command` and to every `rest:` sensor except `/health`, as shown under [Advanced REST API Features](#advanced-rest-api-features). |
| `POST /api/generate` returns `404 Not Found` for `conversation_id` | Conversation was ephemeral, deleted, or never existed | Omit `conversation_id` (and set `"ephemeral": false`) to start a new persistent conversation. |
| `POST /api/generate` returns `504 Gateway Timeout` | Long video analysis or tool turn exceeded `timeout` | Raise `timeout` in the request payload (and `rest_command` `timeout`), or switch to `"async": true` with `event_type`. |
| New App version is not visible in Home Assistant Updates | Supervisor App Store cache has not refreshed from GitHub | Run `ha store reload` or click **Settings → Apps → App Store → ⋮ → Check for updates**. |
| `github_auth: "invalid"` / Home Assistant persistent notification about `github_token` | GitHub rejected `github_token` (`HTTP 401` — invalid, expired, or revoked), so `GH_TOKEN` was withheld | Generate a new Fine-Grained PAT on GitHub, update or clear `github_token` in App **Configuration**, and restart the app. |
| Files saved under `/root/<custom>` disappeared after App upgrade | Only `/data/*` and mapped HA volumes persist across image rebuilds | Store files under `/homeassistant` (`/config`) or `/data/workspace` (`~/workspace`). |

---

## Support & Feedback

If this app saves you time, consider giving it a ⭐ on [GitHub](https://github.com/morhimi/ha-antigravity-app) to help other Home Assistant users find it. For bug reports or feature requests, please open an [issue](https://github.com/morhimi/ha-antigravity-app/issues).
