# Antigravity Home Assistant App (`ha-antigravity-app`) Workspace Rules

## 1. Mandatory Documentation & Metadata Sync on Every Change
Never bump a version, rename the App, or add/change configuration options, REST API parameters, or persistence paths without updating **all** user-facing documentation in the same commit:
1. [antigravity/config.yaml](file:///Users/mor/projects/home_assistant/ha-antigravity-app/antigravity/config.yaml): Update `version`, `name`, `options`, and `schema` (omitting keys set to Home Assistant App schema defaults).
2. [antigravity/translations/en.yaml](file:///Users/mor/projects/home_assistant/ha-antigravity-app/antigravity/translations/en.yaml): Add/update UI names and descriptions for every `config.yaml` option.
3. [antigravity/DOCS.md](file:///Users/mor/projects/home_assistant/ha-antigravity-app/antigravity/DOCS.md): Document every config option, `/data` persistence symlink, `/health` behavior, and keep the `rest_command.antigravity_generate` YAML payload template synchronized with all supported `POST /api/generate` parameters.
4. [antigravity/README.md](file:///Users/mor/projects/home_assistant/ha-antigravity-app/antigravity/README.md), root [README.md](file:///Users/mor/projects/home_assistant/ha-antigravity-app/README.md), and [llms.txt](file:///Users/mor/projects/home_assistant/ha-antigravity-app/llms.txt): Keep the App display name (`name:` in `config.yaml`), feature summaries, model catalog examples, HTTP routes/parameters, `rest_command.antigravity_generate` YAML block (must match `antigravity/DOCS.md` verbatim), and Blueprint link aligned.
5. [blueprints/automation/antigravity_camera_vision.yaml](file:///Users/mor/projects/home_assistant/ha-antigravity-app/blueprints/automation/antigravity_camera_vision.yaml): Keep model selector `options:` a subset of `schema.default_model` in `antigravity/config.yaml`.
6. [antigravity/CHANGELOG.md](file:///Users/mor/projects/home_assistant/ha-antigravity-app/antigravity/CHANGELOG.md): Prepend a `## <version>` entry matching `config.yaml`.

## 2. Pre-Push Validation Gate
Before pushing any commit to `main`:
1. Run `python3 -m unittest discover -s tests -v` (executes API, remote-lib, usage-summary, and doc/S6-layout consistency checks).
2. Keep `.github/workflows/*.yaml` lines <= 120 characters for zero-warning `yamllint` runs, and write Python 3.11+ `ruff`-clean code (`datetime.fromisoformat(raw)` directly without `.replace("Z", "+00:00")` for `FURB162`, `datetime.UTC` for `UP017`, `.encode()` / `.decode(errors="replace")` without redundant `"utf-8"` for `UP012`, and parenthesized multiline string concatenations for `ISC004`).
3. If a follow-up lint-fix commit on `main` only touches `tests/` (not `antigravity/**`), manually run `gh workflow run builder.yaml --ref main` after CI passes so `Builder` publishes the bumped version.
