# Home Assistant App: Google Antigravity (Gemini AI)

[![GitHub Release](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/version.svg)](https://github.com/morhimi/ha-antigravity-app/releases)
[![Active Installs](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/active-installs.svg)](https://analytics.home-assistant.io/)
[![GitHub Stars](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/stars.svg)](https://github.com/morhimi/ha-antigravity-app/stargazers)
[![GHCR Downloads](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/downloads.svg)](https://github.com/morhimi/ha-antigravity-app/pkgs/container/app-antigravity)
[![Supports amd64 Architecture](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/amd64.svg)](#)
[![Supports aarch64 Architecture](https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/aarch64.svg)](#)
[![Lint, Security & Smoke Test](https://github.com/morhimi/ha-antigravity-app/actions/workflows/lint.yaml/badge.svg)](https://github.com/morhimi/ha-antigravity-app/actions/workflows/lint.yaml)

Run the **Google Antigravity CLI (`agy`)** 24/7 on your Home Assistant server with native **Remote Control**, a **local Gemini REST API**, and an integrated **Home Assistant Ingress Web Terminal**.

## Features

- **24/7 Remote Control Daemon**: Runs `agy remote-control` supervised by `s6-overlay` so you can start, inspect, and control agent sessions from any web browser ([antigravity.google.com](https://antigravity.google.com/)) or the mobile app—without keeping your laptop awake.
- **Local REST API for Automations (`agy-api`)**: Built-in async HTTP bridge on port `8120` (`POST /api/generate`, `GET /api/usage`, `POST /api/conversations/compact`, `POST /api/cleanup-orphans`, and `GET /health`) allowing Home Assistant automations (`rest_command`) to run text and multimodal prompts (`/media` snapshots, `.mp4` video clips, audio, PDFs, and Office/OpenDocument docs & spreadsheets on `agy >= 1.6.1`) against your Antigravity subscription (`gemini-helium-low`), monitor account quota, and run with read-only file analysis (`read_only`), an optional bearer token (`api_token`), ephemeral single-shot cleanup (`ephemeral`), structured JSON schemas (`json_schema`), `conversation_id`, and non-blocking `202 Accepted` event callbacks.
- **Sidebar Web Terminal (Ingress)**: Includes `ttyd` integrated directly into the Home Assistant UI for easy first-time Google Account sign-in and interactive sessions that keep running in `tmux` when you close the tab.
- **Persistent State & Self-Updates**: Credentials, conversations, skills, rules, plugins, SSH keys, `~/.local`, `~/workspace`, and CLI binaries are persisted in `/data` across app updates and host reboots.
- **Built-In Home Assistant Rules & Skills**: Ships generic out-of-the-box Antigravity defaults in `/data/.gemini/config/` (`home-assistant-environment.md` global rule plus `home-assistant-core-admin` with stdlib WebSocket client `ha_ws.py`, `home-assistant-antigravity-api`, and `home-assistant-recorder-optimization`), synced via `agy-sync-defaults` with 3-way auto-merge and `status|diff|ack` conflict handling (plus an Ingress banner notice) so upgrades never overwrite user edits.
- **Home Assistant Native Tooling**: Built on Debian 13 (`trixie`) with the official `ha` CLI (`ha core check`, `ha core restart`, `ha core logs`), `gh` (GitHub CLI, with optional `github_token` PAT authentication for `gh` and HTTPS `git`), `git`, `python3`, `ripgrep`, `jq`, and automatic configuration for Home Assistant's `/api/mcp` Model Context Protocol server.

## Support & Feedback

Finding this app helpful? Give it a ⭐ on [GitHub](https://github.com/morhimi/ha-antigravity-app) or open an [issue](https://github.com/morhimi/ha-antigravity-app/issues) for bugs and feature requests.
