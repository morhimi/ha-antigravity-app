# Google Antigravity CLI & Gemini AI App (Add-on) for Home Assistant

[![GitHub Release](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/version.svg)](https://github.com/morhimi/ha-antigravity-app/releases)
[![Active Installs](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/active-installs.svg)](https://analytics.home-assistant.io/)
[![GitHub Stars](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/stars.svg)](https://github.com/morhimi/ha-antigravity-app/stargazers)
[![GHCR Downloads](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/downloads.svg)](https://github.com/morhimi/ha-antigravity-app/pkgs/container/app-antigravity)
[![Build & Publish](https://github.com/morhimi/ha-antigravity-app/actions/workflows/builder.yaml/badge.svg)](https://github.com/morhimi/ha-antigravity-app/actions/workflows/builder.yaml)
[![Lint, Security & Smoke Test](https://github.com/morhimi/ha-antigravity-app/actions/workflows/lint.yaml/badge.svg)](https://github.com/morhimi/ha-antigravity-app/actions/workflows/lint.yaml)
[![Auto-Update Upstream Dependencies](https://github.com/morhimi/ha-antigravity-app/actions/workflows/auto-update.yaml/badge.svg)](https://github.com/morhimi/ha-antigravity-app/actions/workflows/auto-update.yaml)
[![Supports amd64 Architecture](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/amd64.svg)](#)
[![Supports aarch64 Architecture](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/aarch64.svg)](#)
[![License: MIT](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/license.svg)](./LICENSE)

[![Open your Home Assistant instance and show the add app repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmorhimi%2Fha-antigravity-app)

Run **Google Antigravity CLI (`agy`)** and **Google Gemini / Claude models** 24/7 natively inside **Home Assistant OS / Supervised** as an always-on App (Add-on) — complete with **Remote Control**, **Model Context Protocol (MCP)** integration, and a **local REST API bridge (`:8120`)** for multimodal camera, doorbell video, and smart-home automations.

---

## Key Features & Capabilities

### [Google Antigravity (Gemini AI) (`antigravity`)](./antigravity)

- **Local Gemini Multimodal REST API Bridge (`:8120/api/generate`)**:
  Trigger **Google Gemini** directly from Home Assistant automations (`rest_command` with `response_variable`) using your existing Google Antigravity / Google AI subscription — **no free-tier AI Studio `429` rate limits**. Supports native multimodal analysis of `/media/...` security camera snapshots, doorbell `.mp4` video clips, audio files, PDFs, and Office/OpenDocument documents & spreadsheets (`agy >= 1.6.1`, with page/sheet/time-range slicing), plus structured JSON outputs (`json_schema`), conversation continuity (`conversation_id`), and non-blocking `202 Accepted` event callbacks.
- **24/7 Remote Control Daemon (`agy remote-control`)**:
  Supervised by `s6-overlay` so you can start, monitor, and control autonomous coding and smart-home management sessions from any browser at [antigravity.google.com](https://antigravity.google.com/) or the mobile app (iOS / Android) without keeping your laptop awake.
- **Native Home Assistant MCP Server Integration (`/api/mcp`)**:
  Automatically provisions `~/.gemini/config/mcp_config.json` to connect Antigravity to your Home Assistant Model Context Protocol server, giving Gemini live context over entities, automations, scripts, and device states.
- **Home Assistant Ingress Web Terminal (`ttyd`)**:
  One-click interactive terminal inside the Home Assistant sidebar (`Antigravity`), kept alive in `tmux` when you close the tab and reachable only through Ingress, for initial Google Account OAuth sign-in and interactive `agy` CLI sessions.
- **Full Persistence Across Updates & Reboots (`/data`)**:
  Google OAuth tokens, conversation transcripts, skills, rules, plugins, SSH keys (`/data/.ssh/id_ed25519`), user tools (`/data/.local`), workspace files (`/data/workspace`), and in-place CLI self-updates persist across container restarts and App upgrades.
- **Built-In Home Assistant Rule & Skills (Upgrade-Safe)**:
  Bundles generic Antigravity knowledge out of the box (`home-assistant-environment.md` global rule plus `home-assistant-core-admin` with zero-dependency WebSocket client `ha_ws.py`, `home-assistant-antigravity-api`, and `home-assistant-recorder-optimization`), synced via `agy-sync-defaults` with 3-way auto-merge and `status|diff|ack` conflict handling so user edits and custom skills are never overwritten.
- **Pre-Installed Smart-Home & Developer Tooling**:
  Built on Debian 13 (`trixie`) for `amd64` and `aarch64` (`ghcr.io/morhimi/app-antigravity`) with the official `ha` CLI, `gh` (GitHub CLI, with optional `github_token` PAT support), `git`, `python3`, `ripgrep`, `jq`, `curl`, and `openssh-client`.

---

## Comparison: Free-Tier Gemini API vs. Antigravity App (`ha-antigravity-app`)

Many Home Assistant users connect **Google Gemini** using a **Free-Tier Google AI Studio API Key** for doorbell and security camera analysis, which exposes private home camera footage to model training/human review and hits strict `429` rate limits:

| Feature / Concern | Free-Tier Google AI Studio API Key | Pay-As-You-Go Cloud Billing API Key | **Antigravity Home Assistant App (`agy`)** |
| :--- | :--- | :--- | :--- |
| **Privacy & Model Training** | ⚠️ **Used to train Google models & subject to human review** (not suitable for home security cameras) | ✅ **Private** (Not used to train models) | ✅ **Private** (Governed by paid/workspace subscription terms & configurable telemetry) |
| **Cost Model** | Free (`$0`) | Metered per-token billing (can spike if a camera motion loop triggers hundreds of video analyses) | **Included in your flat-rate Google AI / Antigravity subscription** (predictable monthly cost) |
| **Rate Limits & Reliability** | ❌ Frequent `429 Resource Exhausted` errors on video clips | ✅ High | ✅ **High** (Paid tier priority + built-in async concurrency queue) |
| **Models Available** | Limited free-tier subset | Per-token pricing (flagship models get expensive fast for video) | **`gemini-helium-*`**, **`gemini-4-neon-*`**, **`gemini-4-carbon-*`**, **`gemini-4-hydrogen-*`**, **`gemini-pro-orchestrator*`**, **`claude-sonnet-5-5-*`**, **`claude-opus-5-5-*`** |
| **Multimodal Media Support** | Requires custom integration or base64 upload | Requires custom integration or base64 upload | **Native file paths** (`.mp4` video clips, `.jpg`/`.png` snapshots, audio, PDFs, Office/OpenDocument docs & spreadsheets) |
| **Autonomous Smart-Home Agent** | ❌ Prompt-in / Text-out only | ❌ Prompt-in / Text-out only | ✅ **Full 24/7 Agent (`agy remote-control`)** + native Home Assistant **MCP (`/api/mcp`)** & `ha` CLI |

---

## Popular Home Assistant + Gemini / Antigravity Use Cases

1. **Multimodal Camera & Doorbell Video Analysis (No `429` Quota Errors)**:
   Pass recorded `.mp4` clips or `.jpg` snapshots from `/media/...` to `POST http://68eea963-antigravity:8120/api/generate` and receive structured descriptions for mobile push notifications or TTS announcements.
2. **Autonomous Home Assistant Configuration & Debugging via Remote Control**:
   Open [antigravity.google.com](https://antigravity.google.com/) from your phone or browser to ask your Home Assistant `agy` instance to inspect `/homeassistant/configuration.yaml`, write automations, check logs via `ha core logs`, or debug integrations.
3. **Fleet & Network Management via Persistent SSH**:
   Use the auto-generated `/data/.ssh/id_ed25519.pub` key to let Antigravity manage OpenWrt routers, ESPHome nodes, or local Linux servers directly from your Home Assistant host.

---

## Example: Calling Gemini from a Home Assistant Automation (`rest_command`)

Add to your `/homeassistant/configuration.yaml`:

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

Then invoke it in any automation or script with `response_variable`:

```yaml
action: rest_command.antigravity_generate
data:
  prompt: "Describe who is at the front door in one sentence."
  files:
    - "/media/doorbell/latest_clip.mp4"
  model: "gemini-helium-low"
response_variable: agy_res
```

The clean model output is returned in `{{ agy_res['content']['response'] }}`. Port `8120` is internal to the Home Assistant Docker network by default (`http://68eea963-antigravity:8120`, where `68eea963` is the repository URL hash prefix; opt in under **Network** to expose it on your LAN — **do not expose `:8120` to untrusted networks**, and set `api_token` so callers need a bearer token). Single-shot API calls default to `"ephemeral": true` so frequent automations clean up after themselves and do not clutter your interactive conversation history. Calls with `files` are read-only by default, so text in a camera image cannot make the agent change anything (`"read_only": false` lifts this). You can also pass `"ephemeral": false` + `"conversation_id"` for multi-turn context, `"json_schema"` for deterministic structured JSON outputs (`agy_res['content']['structured']`), or `"async": true` + `"event_type"` for non-blocking `202 Accepted` event callbacks. See the full [App Documentation (`antigravity/DOCS.md`)](./antigravity/DOCS.md) for all configuration options and REST API schemas, or [llms.txt](./llms.txt) for a compact AI-agent reference.

### One-Click Camera / Doorbell Blueprint

After adding the `rest_command` above, import the ready-to-use camera/doorbell notification blueprint into Home Assistant:

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmorhimi%2Fha-antigravity-app%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fantigravity_camera_vision.yaml)

---

## Quick Installation

1. Click the **Add Repository to My Home Assistant** button at the top of this page, or in Home Assistant navigate to:
   **Settings → Apps → App Store → ⋮ (top right) → Repositories** and add:
   ```text
   https://github.com/morhimi/ha-antigravity-app
   ```
2. Find **Google Antigravity (Gemini AI)** in the App Store and click **Install**.
3. Toggle **Start on boot**, **Watchdog**, and **Show in sidebar**, then click **Start**.
4. Click **Open Web UI** (or **Antigravity** in the sidebar) to complete the one-time Google Account sign-in. Once signed in, both the `agy remote-control` daemon and the `agy-api` REST server on port `8120` run automatically.

### Beta / Testing Channel

To test upcoming changes side-by-side with the stable app (with isolated `/data`, OAuth session, sidebar tab, and REST API hostname), add the `#beta` branch as a separate repository in Home Assistant:

```text
https://github.com/morhimi/ha-antigravity-app#beta
```

---

## Support & Feedback

If this app is useful in your Home Assistant setup, consider giving the repository a ⭐ on [GitHub](https://github.com/morhimi/ha-antigravity-app) to help other Home Assistant users discover it. Found a bug or have a feature idea? Open an [issue](https://github.com/morhimi/ha-antigravity-app/issues).

---

## License

MIT License — see [LICENSE](./LICENSE).
