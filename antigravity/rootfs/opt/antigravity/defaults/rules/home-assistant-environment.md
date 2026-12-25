---
trigger: always_on
description: Core Home Assistant container paths, control planes, and configuration safety invariants.
---

# Home Assistant Container Environment & Safety Invariants

## Container & Persistence Layout
- `/homeassistant` (symlinked at `/config`): Persistent Home Assistant configuration (`rw`).
- `/media`, `/share`, `/backup`, `/local_apps`, `/app_configs` (`rw`), and `/ssl` (`ro`): Persistent mapped host volumes.
- `/data` (`/data/.gemini`, `/data/.ssh`, `/data/.local`, `/data/workspace`, `/data/bin/agy`, `/data/.gitconfig`): Persisted via `/root/...` symlinks across App rebuilds. Never store persistent work in ad-hoc `/root/<dir>` paths outside these symlinks.
- **Bundled rule/skill updates**: On App upgrades, `agy-sync-defaults` auto-merges non-conflicting upstream updates into customized bundled files via 3-way merge and records conflicts in `/data/.gemini/config/.bundled-defaults.pending`. When asked to merge bundled updates (or if `.bundled-defaults.pending` exists), run `agy-sync-defaults diff`, semantically merge the new upstream additions into the user's file without dropping customizations, and run `agy-sync-defaults ack <rel_path>`.

## Available Control Planes
- **Home Assistant REST & Supervisor APIs**: Authenticate with `Authorization: Bearer $SUPERVISOR_TOKEN` against `http://supervisor/core/api/...` (Core) and `http://supervisor/...` (Supervisor Apps/OS/logs).
- **Home Assistant Core WebSocket API**: `ws://supervisor/core/websocket` using `$SUPERVISOR_TOKEN` (registries, Lovelace dashboards, traces, statistics adjustments).
- **CLIs & MCP**: `ha` CLI (`ha core check`, `ha core logs`, `ha store reload`), `gh` CLI (if `github_token` is configured), and the `home-assistant` MCP server (`/api/mcp`) when enabled.

## Mandatory Safety & Verification Invariants
1. **Always validate YAML before reloading or restarting**: Run `POST http://supervisor/core/api/config/core/check_config` (or `ha core check`) after any YAML edit and confirm `"result": "valid"`.
2. **Always test Jinja2 templates separately**: `check_config` validates YAML syntax only, not Jinja filters, tests, or runtime branches. Evaluate templates via `POST http://supervisor/core/api/template`.
3. **Prefer domain reloads over Core restarts**: Use `POST http://supervisor/core/api/services/<domain>/reload` when supported rather than restarting Core.
4. **Never hand-edit `/config/.storage/*` while Core is running**: Always mutate entity, device, area, floor, label, or dashboard state through the Core WebSocket API.
5. **Act directly through sanctioned APIs**: Never ask the user to click in the Home Assistant UI for tasks that Core REST, WebSocket, Supervisor, or MCP APIs can perform directly.
