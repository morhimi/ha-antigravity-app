# Changelog

## 1.12.0

**Check these before updating:**

- `POST /api/generate` calls with `files` are now read-only by default: `agy` can look at the files but cannot run commands, write files, open URLs, or call MCP tools, whatever text an image contains. Pass `"read_only": false` for calls that must act on what they see.
- REST API calls now follow `permission_mode`. They used to run with `--dangerously-skip-permissions` in every mode. Nothing changes under `turbo` (the default); in the other modes, actions that need approval are denied because nobody is there to approve them. Such a call returns HTTP `403` with the missing permission, or `200` with a `denied` field if `agy` could still answer.
- For synchronous calls, time spent waiting for a free slot now counts towards `timeout`.

**Security**

- Put the Ingress web terminal behind an `nginx` gate that accepts only Home Assistant's Ingress proxy. `ttyd` now listens on loopback, so other apps on the internal network can no longer open the root shell on port `8099`.
- Added an optional `api_token`. When set, every REST API route except `GET /health` requires `Authorization: Bearer <token>`.

**Fixed**

- `agy` opens normally again with `permission_mode` set to `default` or `request_review`. The app wrote an `agentMode` value that `agy` rejects, so it stopped at a "Settings Error" screen. Existing settings are repaired on the next start.
- Google sign-in from the web terminal no longer depends on clicking a link that is split across lines. While a sign-in link is on screen, a bar offers the complete link and a box for the authorization code.
- Links in the web terminal are opened directly, because the Home Assistant apps for iOS and macOS block the empty window used before. The terminal also fits phone screens now.
- The web terminal now runs in a persistent `tmux` session, so closing the tab no longer ends a running agent and every tab shows the same session.
- Timed-out REST API calls stop `agy` and everything it started, instead of leaving child processes behind.
- A call that times out while `agy` is still running a command returns HTTP `504` instead of `500`.
- A synchronous call is stopped when its client disconnects, including while it is still queued, so abandoned requests no longer use quota.
- `"async": "false"` is no longer treated as true, and invalid `async` values return HTTP `400`.
- The `tmux` status bar no longer starts `agy --version` every 15 seconds.

## 1.11.0

- Applied Debian security upgrades (`apt-get upgrade -y`) during the Docker build to remediate base-image OS CVEs (`libc6`, `libc-bin`, `passwd`, `login.defs`, and future Debian security updates automatically).
- Removed the unused `/usr/bin/tempio` binary inherited from the base image to eliminate its upstream Go CVEs, bringing Trivy `CRITICAL`/`HIGH` container alerts to zero.
- Enabled `Lint, Security & Smoke Test` on pushes to `main` so GitHub's default Security tab stays in sync after stable promotions.
- Upgraded `agy-sync-defaults` with deterministic 3-way auto-merge (`git merge-file`) against a cached baseline (`.bundled-defaults.base/`), pending conflict tracking (`.bundled-defaults.pending`), `status`/`diff`/`ack`/`banner` subcommands, an Ingress welcome banner notice, and agent merge guidance in `home-assistant-environment.md`.

## 1.10.5

- Added a bundled cross-platform iOS & Android camera/doorbell AI notification reference (`references/camera-notifications.md`) under `home-assistant-antigravity-api` covering OS-split notification payloads, iOS fragmented-MP4 (`fMP4`) faststart remuxing without `content-type: mp4`, optional post-AI-filter Android GIF previews with JPG fallback, and hang-safe `mode: parallel` `camera.record` orchestration with bounded `wait_for_trigger` and timeout recovery.
- Added Home Assistant debugging gotchas to the bundled `home-assistant-core-admin` skill (`/media/local/` checks against Core with LLAT and TLS awareness, `shell_command` `?return_response`, `trace/list` vs `trace/get` YAML `id` behavior, and `persistent_notification.*` state visibility).
- Refreshed the base image with the latest upstream `agy` CLI (`1.6.4`) and updated root `README.md` model wording.

## 1.10.4

- Exported `AGY_CLI_DISABLE_AUTO_UPDATE=true` across container services (`ttyd`, `agy-remote`, `agy-api`) when `auto_update_cli: false` (and cleared it when `true`) so `agy`'s built-in background auto-updater honors the app toggle (`agy >= 1.6.2`).
- Verified `AGY_CLI_DISABLE_AUTO_UPDATE=true` in the CI container smoke test.

## 1.10.3

- Updated Home Assistant CLI (`ha`) from `6.1.1` to `6.2.0`.

## 1.10.2

- Upgraded `openssl`, `libssl3t64`, and `openssl-provider-legacy` during the Docker build to remediate `CVE-2026-107494` and `CVE-2026-124709` (6 HIGH Trivy alerts in `base-debian:trixie`).
- Hardened `/api/generate` validation in `agy-api-server.py` against CLI flag injection by enforcing allowlists/patterns on `model`, `effort` (`none|low|medium|high|xhigh|max`), and `conversation_id`, fixed `timeout` parsing so `0` and booleans return HTTP `400` instead of falling back to `DEFAULT_TIMEOUT`, and broadened the multimodal prompt directive for PDFs and Office/OpenDocument files (`agy >= 1.6.1`).
- Removed stale `home-assistant` MCP entries in `init-antigravity.sh` when `ha_mcp_token` is cleared (even if `ha_mcp_enabled: true`) and enforced `chmod 600` when creating an empty `mcp_config.json`.
- Updated `README.md`, `antigravity/README.md`, `antigravity/DOCS.md`, and `llms.txt` to document `agy 1.6.1` PDF/Office/spreadsheet multimodal reading, set example `rest_command` `timeout` to `130`s (`api_timeout + 10`s), and add a clear warning against exposing unauthenticated port `8120` to untrusted networks.
- Extracted the `#beta` metadata patcher from `builder.yaml` into `scripts/patch_beta_metadata.py` and added unit tests covering beta metadata patching, `init-antigravity.sh` shell-rc `PATH` healing, and `agy-welcome` login fallbacks.

## 1.10.1

- Fixed `PATH` pollution caused by upstream `agy` `install.sh` running `agy install --dir ...` during Docker build and updates (which prepended `/opt/antigravity/bin` and `/tmp/agy-update-stage` ahead of `/data/bin` in `/root/.bashrc` / `/root/.profile`, causing interactive `agy` commands to run the stale baked-in binary). Runs `install.sh` under a throwaway `HOME` and automatically strips stale entries from existing shell rc files on startup.
- Reused `check_upstream_update` from `agy-remote-lib.sh` on boot so `init-antigravity` skips redundant downloads when `/data/bin/agy` is already at the latest manifest version.
- Switched first-time Ingress sign-in in `agy-welcome` to `agy login --no-browser` (with fallback to `-p` on older binaries), switched auth checks in `agy-welcome` and `/health` to `agy login --status` (with state-file fallback), and added `agy agentview` to the welcome banner commands.
- Surfaced account eligibility and browser verification URLs directly in the Ingress banner (`agy-usage-summary`) instead of hiding them behind `unavailable`.
- Added `none` to recognized `effort` levels in `agy-api-server.py` and API documentation (model-dependent).

## 1.10.0

- Added `Gemini Helium` models (`gemini-helium-low`, `gemini-helium-medium`, `gemini-helium-high`, `gemini-helium-xhigh`) to the `default_model` catalog in `config.yaml` and the camera vision blueprint.
- Changed the default REST API model (`default_model` / `AGY_DEFAULT_MODEL`) and blueprint default from `gemini-4-hydrogen-low` to `gemini-helium-low`.
- Removed retired `gemini-pro-orchestrator-argon` from the `default_model` dropdown to match `agy models` (`agy v1.6.0`).

## 1.9.0

- Added built-in, generic Antigravity Home Assistant defaults synced safely into `/data/.gemini/config/` on startup via SHA-256 manifest tracking (`.bundled-defaults.sha256`, preserving user-modified rules/skills across upgrades):
  - Global always-on rule `rules/home-assistant-environment.md` (container persistence paths, Supervisor/Core/WebSocket/MCP control planes, `check_config` & `/template` validation invariants).
  - Skill `home-assistant-core-admin` + zero-dependency Python 3 stdlib WebSocket client `scripts/ha_ws.py` (registries, Lovelace, traces, domain reload nuances, stale-entity safety checklist).
  - Skill `home-assistant-antigravity-api` (dynamic `/addons/self/info` hostname discovery, canonical `rest_command` template, timeout/ephemeral tuning, quota sensors, maintenance endpoints).
  - Skill `home-assistant-recorder-optimization` (read-only SQLite audit queries, safe `recorder.purge` / `purge_entities`, and `recorder/adjust_sum_statistics` spike repair).

## 1.8.1

- Added automatic `github_token` validation against `https://api.github.com/user` on container startup and every 24 hours (`agy-github-auth`), withholding `GH_TOKEN`/`GITHUB_TOKEN` and the HTTPS `git` helper on HTTP `401` rejection so a stale PAT cannot break public `gh`/`git` operations.
- Added Home Assistant persistent notifications (`antigravity_github_token_invalid` on HTTP `401`, `antigravity_github_token_expiring` when `<= 7` days remain, auto-dismissed once fixed or cleared).
- Updated the Ingress sidebar banner (`@<login>`, expiry countdown, offline `unverified`, or `INVALID / EXPIRED`) and added `github_auth` (`valid|invalid|unverified|unconfigured`) to `GET /health`.

## 1.8.0

- Added optional `github_token` (`password?`) configuration option to export `GH_TOKEN` and `GITHUB_TOKEN` across all container services (`ttyd`, `agy-remote`, `agy-api`).
- Pre-installed the GitHub CLI (`gh`) in the container image and automatically configured a GitHub-scoped HTTPS `git` credential helper (`!/usr/bin/gh auth git-credential`) in `/data/.gitconfig` when `github_token` is set (and cleaned it up when unset), without writing plaintext credentials to disk.
- Added a non-sensitive `GitHub Auth` status indicator to the Ingress sidebar welcome banner when configured.

## 1.7.2

- Relocated the S6-overlay v3 `user` service bundle from `/etc/s6-overlay/s6-rc.d/user/contents.d/` to `/etc/s6-overlay/user-bundles.d/user/contents.d/`, eliminating the `s6-overlay >= 3.2.3.2` boot deprecation warning.

## 1.7.1

- Displayed live account quota usage (5-hour and weekly remaining percentages with color-coded progress bars and reset countdowns) directly in the Antigravity sidebar Ingress welcome banner once signed in (`agy-usage-summary`), reusing the local `/api/usage` 60s cache when available and falling back to `agy usage --json`.
- Added `agy usage` to the Ingress banner quick-commands list.

## 1.7.0

- Migrated container lifecycle from legacy S6 v2 (`/etc/cont-init.d`, `/etc/services.d`) to native S6-overlay v3 `/etc/s6-overlay/s6-rc.d/` (`oneshot` `init-antigravity` + `longrun` `ttyd`, `agy-remote`, and `agy-api` with explicit dependencies and `#!/command/with-contenv bashio`).
- Hardened default network exposure by setting `ports: 8120/tcp: null` in `config.yaml` (Home Assistant Core continues reaching `http://68eea963-antigravity:8120` over the internal Docker network; users who want LAN access can opt in via the App Network settings).
- Added `backup_exclude: ["bin/*"]` to exclude the ~225 MB auto-restorable `/data/bin/agy` binary from Home Assistant backups (relying on the native Docker `HEALTHCHECK` for Supervisor Watchdog supervision).
- Updated `blueprints/automation/antigravity_camera_vision.yaml` model selector options to replace removed `gemini-3.8-flash-low` and `gemini-4-argon-low` entries with `gemini-4-neon-low` and `gemini-4-carbon-low`.

## 1.6.1

- Updated Home Assistant CLI (`ha`) from `6.0.0` to `6.1.1`.
- Updated `ghcr.io/home-assistant/base-debian:trixie` base image (`sha256:a7e1db1748f4`).

## 1.6.0

- Synchronized `config.yaml`'s `default_model` dropdown (20 active models) and `README.md` with `agy 1.5.25`, removing deprecated `gemini-4-argon-*`, `gemini-3.8-flash-*`, and `gpt-oss-120b-medium` entries and baking `agy 1.5.25` into the App image.
- Added `GET /api/usage` (with 60s TTL caching and `?refresh=true` bypass) backed by `agy usage --json`, exposing both structured `groups` and flattened `buckets` (`remaining_percent`, `reset_time`) for Home Assistant quota sensors.
- Mapped unknown `conversation_id` errors (`conversation "<id>" not found`) on `POST /api/generate` and `POST /api/v1/vision` to HTTP `404 Not Found` instead of `500 Internal Server Error`.
- Enhanced ephemeral conversation cleanup to invoke native `agy conversations clean --yes <id>` (removing child subagents) before defense-in-depth file/SQLite/protobuf cleanup, and added `POST /api/conversations/compact` (`dry_run`, `delete_backups`, optional `conversation_ids`) backed by `agy conversations compact --yes`.
- Enabled `set -g allow-passthrough on` in the default `/data/.tmux.conf` template for Kitty graphics protocol passthrough (`AGY_CLI_GRAPHICS=kitty`) over SSH.

## 1.5.7

- Synchronized `config.yaml`'s `default_model` dropdown (27 models) and `README.md` with `agy 1.5.18`, adding `gemini-4-neon-*`, `gemini-4-carbon-*`, and `gemini-pro-orchestrator-{neon,,argon}` while removing deprecated `gemini-pro-orchestrator-g1-pro`.
- Updated `agy-api-server.py` to pass `--disable-slash-commands` by default (configurable per request via `disable_slash_commands`) and native `--print-timeout <timeout>s` for graceful timeout shutdown and ephemeral cleanup before the hard process kill backstop.

## 1.5.6

- Updated `_cleanup_ephemeral_conversation_sync` and `_prune_orphaned_summaries_sync` in `agy-api-server.py` to atomically filter matching entries out of `jetbox_summaries_proto.pb` and `agyhub_summaries_proto.pb` so `agy` summary reconciliation cannot restore deleted ephemeral or ghost conversations back into `conversation_summaries.db`.
- Executed orphan summary pruning (`agy-api-server.py --prune-orphans`) inside `10-init-antigravity.sh` on container boot before S6 starts `agy-remote`, ensuring `agy remote-control serve` loads only valid existing conversations into memory.

## 1.5.5

- Added ephemeral single-shot conversation support (`ephemeral` request parameter and `default_ephemeral: true` App option / `AGY_DEFAULT_EPHEMERAL`) to `agy-api-server.py` (`POST /api/generate` and `POST /api/v1/vision`), cleaning up temporary `conversations/<id>.db*`, `brain/<id>/`, `annotations/<id>.pbtxt`, and `conversation_summaries.db` rows off the event loop for both sync and async calls while protecting explicitly resumed `conversation_id` sessions.
- Added orphaned ghost-summary and annotation pruning on `agy-api` startup and via `POST /api/cleanup-orphans` so previously evicted conversations no longer appear as broken entries in the UI.

## 1.5.4

- Tracked the active `/data/bin/agy` binary (`inode:mtime` and version) in `agy-remote` so background self-updates or manual `agy update` runs automatically restart only the `agy remote-control` daemon without requiring a full Home Assistant App restart, and promoted newer binaries written to `/root/.local/bin/agy` into `/data/bin/agy`.
- Shortened periodic `auto_update_cli` checks in `agy-remote` from 24 hours to 1 hour using a lightweight upstream release manifest check (`manifests/linux_<arch>.json`) with `agy update` and staged `install.sh` fallback.

## 1.5.3

- Added `gemini-pro-orchestrator-g1-pro` to the `default_model` dropdown in `config.yaml` and updated the model catalog in `README.md`.

## 1.5.2

- Persisted `/root/.local` (`/data/.local`) and `/root/workspace` (`/data/workspace`) across container rebuilds and App upgrades, and documented workspace persistence boundaries in `DOCS.md`.

## 1.5.1

- Updated App display name to `Google Antigravity (Gemini AI)`.

## 1.5.0

- Added structured JSON output support (`json_schema`) to `POST /api/generate`, passing `--json-schema` to `agy` and returning parsed `"structured"` JSON alongside `"response"`.
- Added multi-turn conversation continuity (`conversation_id`) propagation and `--conversation` resume support in `POST /api/generate`.
- Added non-blocking async event mode (`"async": true`, `"event_type"`, optional `"request_id"` / `"metadata"`) returning `202 Accepted` immediately and firing a Home Assistant Core event via the Supervisor API when inference finishes.
- Enhanced `GET /health` with `"authenticated"` (`true`/`false`) and `"agy_version"` telemetry for Home Assistant health monitoring sensors.
- Added a ready-to-import Home Assistant Automation Blueprint (`blueprints/automation/antigravity_camera_vision.yaml`).

## 1.4.6

- Exposed `default_timeout` (`10–600` seconds, default `120`) in App configuration (`config.yaml` / `translations/en.yaml`) and wired `AGY_DEFAULT_TIMEOUT` in `services.d/agy-api/run`.
- Hardened `agy-api-server.py` HTTP request parsing with read timeouts (`408`), payload size limits (`413`), strict `Content-Length` / incomplete-body validation (`400`), and automatic `--add-dir /media` when analyzing media files.
- Updated `10-init-antigravity.sh` to upgrade `/data/bin/agy` from a newer image-baked binary even when `auto_update_cli: false`, and to remove the managed `home-assistant` MCP entry when `ha_mcp_enabled: false`.

## 1.4.5

- Updated Home Assistant CLI (`ha`) from `5.6.0` to `6.0.0`.

## 1.4.4

- Updated the default REST API model (`default_model` / `AGY_DEFAULT_MODEL`) to `gemini-4-hydrogen-low`.
- Expanded the `default_model` dropdown in `config.yaml` to include the new `Gemini 4 Hydrogen` (`low`, `medium`, `high`, `xhigh`), `Claude 5.5` (`sonnet` / `opus`), and `gpt-oss-120b-medium` models alongside `Gemini 3.8 Flash` and `Gemini 4 Argon`.

## 1.4.3

- Hardened `agy-api-server.py` JSON stdout parsing (`_parse_cli_json_output`) to strip any leading CLI warning/banner noise before the JSON object, and added `400 Bad Request` validation for non-object JSON payloads and invalid `timeout` values.

## 1.4.2

- Updated `agy-api-server.py` to invoke `agy` with `--output-format json` and extract the clean final `"response"` and `"usage"` metrics without intermediate tool-call turns or status logs.
- Added a universal, language-agnostic multimodal directive when `files` are attached so `agy` analyzes media directly via native vision rather than spawning shell or `ffmpeg` commands.
- Return `504 Gateway Timeout` on inference timeouts and `400 Bad Request` on malformed JSON payloads.

## 1.4.1

- Increased default REST API inference timeout in `agy-api-server.py` from 60 seconds to 120 seconds (`AGY_DEFAULT_TIMEOUT=120`).

## 1.4.0

- Added local HTTP REST API daemon (`agy-api`, `/usr/local/bin/agy-api-server.py`) supervised by `s6-overlay` on port `8120` (`POST /api/generate` and `GET /health`) so Home Assistant automations (`rest_command`) can invoke `agy -p` with multimodal media files (`files`), prompts (`prompt`), and model selection (`model`, defaulting to `gemini-3.8-flash-low`).
- Added `api_enabled`, `api_port`, and `default_model` configuration options and schema definitions in `config.yaml`.

## 1.3.4

- Updated `ghcr.io/home-assistant/base-debian:trixie` base image (`sha256:d996c8f8ef0`).
- Switched upstream dependency auto-updater to a Pull Request workflow complying with repository branch protection rules.

## 1.3.3

- Log Home Assistant App version and active Antigravity CLI (`agy`) version on container startup (`cont-init.d/10-init-antigravity.sh`), service initialization (`agy-remote`, `ttyd`), and Ingress terminal welcome banner.

## 1.3.2

- Updated `trustedWorkspaces` in `agy-apply-mode` and documentation to match Home Assistant Apps mount paths (`/app_configs` and `/local_apps`).
- Added live release, architecture, and scanner status badges to `README.md`.

## 1.3.1

- Updated Remote Control portal links in documentation and UI translations to `https://antigravity.google.com/`.
- Added `.github/dependabot.yml` for automated weekly GitHub Actions and Docker dependency checks.

## 1.3.0

- Added `ssh_private_key` App configuration option (accepting a file path such as `/ssl/id_ed25519`, a Base64-encoded key, or a raw OpenSSH private key) with automatic public key derivation (`ssh-keygen -y`) and validation.
- Automatically generates a persistent `/data/.ssh/id_ed25519` keypair on first boot if none exists, configures `/data/.ssh/config` (`StrictHostKeyChecking accept-new`), and prints the active SSH public key in the App startup log and Web UI welcome banner.

## 1.2.0

- Added `permission_mode` App configuration option (`turbo`, `auto`, `default`, `request_review`, defaulting to `turbo`) that configures both `~/.gemini/config/config.json` (used by Remote Control / Antigravity 2.0) and `~/.gemini/antigravity-cli/settings.json` (used by interactive CLI sessions), plus pre-trusts Home Assistant workspace directories.

## 1.1.4

- Fixed `agy-remote` healthcheck regex (`Daemon status: active` vs `Daemon state = active`) that caused the supervisor loop to restart the Remote Control daemon every 18 seconds and disconnect active remote sessions.
- Set `ttyd --debug 1` so the 30-second local Docker `HEALTHCHECK` (`HTTP / - 127.0.0.1`) no longer spams `libwebsockets` connection logs.
- Prevented `s6-svwait: fatal: timed out` on container shutdown by exiting immediately in `agy-remote/finish` when stopped cleanly.

## 1.1.3

- Added post-login confirmation banner in the Web UI displaying the clickable `https://antigravity.google.com/` Remote Control portal URL and instance name, and eliminated the duplicate first-time sign-in prompt loop.
- Added periodic 24-hour background `agy update` check in `agy-remote` (when `auto_update_cli: true`) so long-running containers automatically update `agy` and reload the daemon when new upstream versions are released.

## 1.1.2

- Replaced placeholder app icon and logo with the official Google Antigravity icon.
- Automated GitHub Release creation in CI after multi-arch image publication.

## 1.1.1

- Fixed broken/truncated Google OAuth URL in the Ingress web terminal (`ttyd`) by running first-time authentication via `agy -p` directly in `ttyd` (without `tmux` / TUI box margin line-splitting or mouse capture), keeping the entire OAuth URL clickable as a single unbroken link.

## 1.1.0

- Upgraded base image to **Debian 13 (`trixie`)** via `ghcr.io/home-assistant/base-debian:trixie`.
- Updated repository and app configuration (`all_app_configs:rw`, `local_apps:rw`, `io.hass.type=app`, `ghcr.io/morhimi/app-antigravity`) to align with Home Assistant's **Apps** terminology and standards.

## 1.0.0

- Initial release of the **Antigravity CLI (`agy`)** Home Assistant App.
- Multi-arch Debian container (`amd64` and `aarch64`) with `s6-overlay` v3 supervision.
- Supervised `agy remote-control` daemon for 24/7 remote access from [antigravity.google](https://antigravity.google) and mobile devices.
- Integrated Home Assistant Ingress Web UI (`ttyd` + `tmux`) for one-step interactive Google Account sign-in and sidebar terminal access.
- Full persistence in `/data` across app updates and reboots (`~/.gemini`, `~/.ssh`, `~/.config`, `/data/bin/agy`).
- Pre-installed `ha` CLI, `git`, `python3`, `ripgrep`, `fd-find`, `jq`, and automatic Home Assistant MCP (`/api/mcp`) configuration.
