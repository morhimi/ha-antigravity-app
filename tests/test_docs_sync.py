"""
Documentation and configuration consistency checks for ha-antigravity-app.
Ensures config.yaml, translations, DOCS.md, READMEs, CHANGELOG.md,
the Blueprint, and agy-api-server.py stay synchronized across releases.
"""

import importlib.util
import os
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "antigravity"
CONFIG_YAML = APP_DIR / "config.yaml"
TRANSLATIONS_EN = APP_DIR / "translations" / "en.yaml"
DOCS_MD = APP_DIR / "DOCS.md"
APP_README = APP_DIR / "README.md"
ROOT_README = REPO_ROOT / "README.md"
CHANGELOG_MD = APP_DIR / "CHANGELOG.md"
API_SERVER = APP_DIR / "rootfs" / "usr" / "local" / "bin" / "agy-api-server.py"
BLUEPRINT = REPO_ROOT / "blueprints" / "automation" / "antigravity_camera_vision.yaml"
LLMS_TXT = REPO_ROOT / "llms.txt"


def _extract_rest_command_yaml(markdown_text: str, label: str) -> str:
    match = re.search(r"```yaml\n(rest_command:\n.*?)```", markdown_text, re.DOTALL)
    if match is None:
        raise AssertionError(f"Missing `rest_command:` YAML block in {label}")
    return match.group(1).strip()


def _extract_api_routes(api_server_text: str) -> set[str]:
    routes: set[str] = set()
    for single in re.findall(r'if path == "(/[^"]+)"', api_server_text):
        routes.add(single)
    for group in re.findall(r"if path in \(([^)]+)\)", api_server_text):
        routes.update(re.findall(r'"(/[^"]+)"', group))
    return routes


def _extract_generate_params(api_server_text: str) -> set[str]:
    start = api_server_text.find('if path in ("/api/generate", "/api/v1/vision")')
    if start == -1:
        raise AssertionError("Could not locate /api/generate route handler in agy-api-server.py")
    end = api_server_text.find('await _send_json(\n                writer,\n                "404 Not Found"', start)
    block = api_server_text[start:end] if end != -1 else api_server_text[start:]
    return set(re.findall(r'data\.get\("([a-z0-9_]+)"', block))


def _extract_top_level_block_keys(yaml_text: str, section_name: str) -> set[str]:
    keys: set[str] = set()
    in_section = False
    for line in yaml_text.splitlines():
        if re.match(rf"^{re.escape(section_name)}:\s*$", line):
            in_section = True
            continue
        if in_section:
            if line and not line.startswith(" ") and not line.startswith("#"):
                break
            match = re.match(r"^  ([a-z0-9_]+):", line)
            if match:
                keys.add(match.group(1))
    return keys


class TestDocsSync(unittest.TestCase):
    def setUp(self) -> None:
        self.config_text = CONFIG_YAML.read_text(encoding="utf-8")
        self.translations_text = TRANSLATIONS_EN.read_text(encoding="utf-8")
        self.docs_text = DOCS_MD.read_text(encoding="utf-8")
        self.app_readme_text = APP_README.read_text(encoding="utf-8")
        self.root_readme_text = ROOT_README.read_text(encoding="utf-8")
        self.changelog_text = CHANGELOG_MD.read_text(encoding="utf-8")
        self.api_server_text = API_SERVER.read_text(encoding="utf-8")
        self.blueprint_text = BLUEPRINT.read_text(encoding="utf-8")
        self.llms_text = LLMS_TXT.read_text(encoding="utf-8")

    def test_config_options_documented_and_translated(self) -> None:
        option_keys = _extract_top_level_block_keys(self.config_text, "options")
        schema_keys = _extract_top_level_block_keys(self.config_text, "schema")
        translated_keys = _extract_top_level_block_keys(self.translations_text, "configuration")

        self.assertTrue(option_keys, "Expected non-empty options in config.yaml")
        self.assertTrue(option_keys.issubset(schema_keys), f"Options missing from schema: {option_keys - schema_keys}")

        for key in sorted(schema_keys):
            self.assertIn(key, translated_keys, f"Option '{key}' missing from translations/en.yaml")
            self.assertIn(f"`{key}`", self.docs_text, f"Option '{key}' missing from antigravity/DOCS.md")
            self.assertIn(f"`{key}`", self.llms_text, f"Option '{key}' missing from llms.txt")

    def test_app_display_name_synced_across_docs(self) -> None:
        name_match = re.search(r"^name:\s*(.+)$", self.config_text, re.MULTILINE)
        if name_match is None:
            self.fail("Missing 'name' in antigravity/config.yaml")
        app_name = name_match.group(1).strip().strip('"').strip("'")

        for path_label, text in [
            ("antigravity/DOCS.md", self.docs_text),
            ("antigravity/README.md", self.app_readme_text),
            ("README.md", self.root_readme_text),
            ("llms.txt", self.llms_text),
        ]:
            self.assertIn(app_name, text, f"App name '{app_name}' missing from {path_label}")
            self.assertNotIn(
                "# Home Assistant App: Antigravity CLI",
                text,
                f"Stale heading found in {path_label}",
            )

    def test_version_has_changelog_entry(self) -> None:
        ver_match = re.search(r'^version:\s*"([^"]+)"', self.config_text, re.MULTILINE)
        if ver_match is None:
            self.fail("Missing 'version' in antigravity/config.yaml")
        version = ver_match.group(1)
        self.assertRegex(self.changelog_text, rf"(?m)^## {re.escape(version)}\s*$")

    def test_defaults_and_rest_command_params_synced(self) -> None:
        model_match = re.search(r'^\s+default_model:\s*"([^"]+)"', self.config_text, re.MULTILINE)
        timeout_match = re.search(r"^\s+default_timeout:\s*(\d+)", self.config_text, re.MULTILINE)
        if model_match is None or timeout_match is None:
            self.fail("Missing default_model or default_timeout in antigravity/config.yaml")

        default_model = model_match.group(1)
        default_timeout = timeout_match.group(1)

        self.assertIn(f'os.environ.get("AGY_DEFAULT_MODEL", "{default_model}")', self.api_server_text)
        self.assertIn(f'os.environ.get("AGY_DEFAULT_TIMEOUT", "{default_timeout}")', self.api_server_text)
        self.assertIn(default_model, self.docs_text)
        self.assertIn(default_model, self.app_readme_text)
        self.assertIn(default_model, self.root_readme_text)
        self.assertIn(default_model, self.llms_text)
        self.assertIn(default_timeout, self.docs_text)
        self.assertIn(default_timeout, self.llms_text)

        docs_rest_cmd = _extract_rest_command_yaml(self.docs_text, "antigravity/DOCS.md")
        readme_rest_cmd = _extract_rest_command_yaml(self.root_readme_text, "README.md")
        self.assertEqual(
            readme_rest_cmd,
            docs_rest_cmd,
            "rest_command.antigravity_generate YAML snippet drifted between README.md and antigravity/DOCS.md",
        )

        server_params = _extract_generate_params(self.api_server_text)
        self.assertTrue(server_params, "Expected non-empty /api/generate params in agy-api-server.py")
        for param in sorted(server_params):
            self.assertIn(
                f'"{param}"',
                docs_rest_cmd,
                f"/api/generate param '{param}' missing from rest_command YAML in DOCS.md/README.md",
            )
            self.assertIn(f"`{param}`", self.docs_text, f"/api/generate param '{param}' missing from DOCS.md schema")
            self.assertIn(f"`{param}`", self.llms_text, f"/api/generate param '{param}' missing from llms.txt")

        routes = _extract_api_routes(self.api_server_text)
        self.assertTrue(routes, "Expected non-empty HTTP routes in agy-api-server.py")
        for route in sorted(routes):
            self.assertIn(route, self.docs_text, f"HTTP route '{route}' missing from antigravity/DOCS.md")
            self.assertIn(route, self.llms_text, f"HTTP route '{route}' missing from llms.txt")

    def test_default_model_in_schema_dropdown_and_sync_helper(self) -> None:
        default_match = re.search(r'^\s+default_model:\s*"([^"]+)"', self.config_text, re.MULTILINE)
        schema_match = re.search(r"^\s+default_model:\s*list\(([^)]+)\)", self.config_text, re.MULTILINE)
        if default_match is None or schema_match is None:
            self.fail("Missing default_model option or schema list(...) in config.yaml")

        allowed_models = schema_match.group(1).split("|")
        self.assertIn(default_match.group(1), allowed_models)
        self.assertEqual(len(allowed_models), len(set(allowed_models)), "Duplicate models in schema list")

        sync_script = REPO_ROOT / "scripts" / "sync_models.py"
        spec = importlib.util.spec_from_file_location("sync_models", sync_script)
        if spec is None or spec.loader is None:
            self.fail("Could not load scripts/sync_models.py")
        sync_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync_mod)

        parsed = sync_mod.parse_agy_models_output(
            "\r\x1b[2K⠋ Fetching available models...\n"
            "gemini-4-neon-medium\tGemini 4 Neon (Medium)\n"
            "gemini-helium-low     Gemini Helium (Low)\n"
            "gemini-5-new-high\tGemini 5 New (High)\n"
        )
        self.assertEqual(parsed, ["gemini-4-neon-medium", "gemini-helium-low", "gemini-5-new-high"])
        updated, added, removed = sync_mod.build_updated_config(self.config_text, parsed)
        self.assertEqual(added, ["gemini-5-new-high"])
        self.assertIn("gemini-4-neon-high", removed)
        self.assertIn("list(gemini-helium-low|gemini-4-neon-medium|gemini-5-new-high)", updated)

    def test_rest_command_name_matches_blueprint(self) -> None:
        self.assertIn("antigravity_generate:", self.docs_text)
        self.assertIn("antigravity_generate:", self.root_readme_text)
        self.assertIn("action: rest_command.antigravity_generate", self.blueprint_text)
        self.assertNotIn("antigravity_vision:", self.docs_text)

    def test_blueprint_structure_and_models_valid(self) -> None:
        self.assertIn("domain: automation", self.blueprint_text)
        for input_name in ("trigger_entity", "camera_entity", "prompt", "model", "notify_device", "cooldown_seconds"):
            self.assertRegex(self.blueprint_text, rf"(?m)^\s+{re.escape(input_name)}:\s*$")

        schema_match = re.search(r"^\s+default_model:\s*list\(([^)]+)\)", self.config_text, re.MULTILINE)
        if schema_match is None:
            self.fail("Missing schema.default_model list(...) in config.yaml")
        allowed_models = set(schema_match.group(1).split("|"))

        options_block = re.search(
            r"^\s+options:\n((?:\s+-\s+[^\n]+\n)+)",
            self.blueprint_text,
            re.MULTILINE,
        )
        if options_block is None:
            self.fail("Missing model select options in blueprint")
        blueprint_models = re.findall(r"^\s+-\s+(\S+)\s*$", options_block.group(1), re.MULTILINE)
        self.assertTrue(blueprint_models)
        for model_id in blueprint_models:
            self.assertIn(
                model_id,
                allowed_models,
                f"Blueprint model '{model_id}' is not in antigravity/config.yaml schema.default_model",
            )

    def test_ha_standards_config_and_s6_v3_layout(self) -> None:
        self.assertNotIn("watchdog:", self.config_text)
        self.assertIn("HEALTHCHECK ", (REPO_ROOT / "antigravity" / "Dockerfile").read_text(encoding="utf-8"))
        self.assertIn("backup_exclude:", self.config_text)
        self.assertIn("8120/tcp: null", self.config_text)
        self.assertFalse((REPO_ROOT / "antigravity" / "rootfs" / "etc" / "cont-init.d").exists())
        self.assertFalse((REPO_ROOT / "antigravity" / "rootfs" / "etc" / "services.d").exists())
        s6_rc = REPO_ROOT / "antigravity" / "rootfs" / "etc" / "s6-overlay" / "s6-rc.d"
        s6_user_bundle = REPO_ROOT / "antigravity" / "rootfs" / "etc" / "s6-overlay" / "user-bundles.d" / "user"
        self.assertFalse((s6_rc / "user").exists(), "Legacy s6-rc.d/user bundle is deprecated in s6-overlay >=3.2.3.2")
        for svc in ("init-antigravity", "nginx", "ttyd", "agy-remote", "agy-api"):
            self.assertTrue((s6_user_bundle / "contents.d" / svc).exists(), f"Missing user-bundles.d entry {svc}")
            self.assertTrue((s6_rc / svc / "type").exists(), f"Missing s6-rc type for {svc}")

    def test_bundled_defaults_frontmatter_generic_and_synced(self) -> None:
        defaults_root = REPO_ROOT / "antigravity" / "rootfs" / "opt" / "antigravity" / "defaults"
        rule_file = defaults_root / "rules" / "home-assistant-environment.md"
        self.assertTrue(rule_file.is_file(), f"Missing bundled global rule: {rule_file}")
        rule_lines = rule_file.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(rule_lines), 50, "Global always_on rule should stay concise (<= 50 lines)")
        rule_text = "\n".join(rule_lines)
        self.assertRegex(rule_text, r"(?m)^trigger:\s*always_on\s*$")
        self.assertRegex(rule_text, r"(?m)^description:\s*.+$")

        expected_skills = (
            "home-assistant-core-admin",
            "home-assistant-antigravity-api",
            "home-assistant-recorder-optimization",
        )
        for skill_name in expected_skills:
            skill_md = defaults_root / "skills" / skill_name / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"Missing bundled skill: {skill_md}")
            skill_text = skill_md.read_text(encoding="utf-8")
            self.assertRegex(skill_text, rf"(?m)^name:\s*{re.escape(skill_name)}\s*$")
            self.assertRegex(skill_text, r"(?m)^description:\s*(?:>-|\S.+)$")

        ha_ws_script = defaults_root / "skills" / "home-assistant-core-admin" / "scripts" / "ha_ws.py"
        self.assertTrue(ha_ws_script.is_file(), f"Missing {ha_ws_script}")
        self.assertTrue(os.access(ha_ws_script, os.X_OK), f"{ha_ws_script} must be executable")

        api_skill_text = (defaults_root / "skills" / "home-assistant-antigravity-api" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        camera_ref = (
            defaults_root / "skills" / "home-assistant-antigravity-api" / "references" / "camera-notifications.md"
        )
        self.assertTrue(camera_ref.is_file(), f"Missing camera notification reference: {camera_ref}")
        self.assertIn("references/camera-notifications.md", api_skill_text)
        for param in sorted(_extract_generate_params(self.api_server_text)):
            self.assertIn(
                f'"{param}"',
                api_skill_text,
                f"/api/generate param '{param}' missing from home-assistant-antigravity-api/SKILL.md",
            )

        forbidden_tokens = ("192.168.", "68eea963", "morhimi")
        for default_file in sorted(p for p in defaults_root.rglob("*") if p.is_file()):
            if (
                "__pycache__" in default_file.parts
                or default_file.suffix in (".pyc", ".pyo")
                or default_file.name == ".DS_Store"
            ):
                continue
            content = default_file.read_text(encoding="utf-8")
            for token in forbidden_tokens:
                self.assertNotIn(
                    token,
                    content,
                    f"Environment-specific token '{token}' found in generic default {default_file}",
                )

    def test_readmes_use_static_github_badges_not_shields_io(self) -> None:
        badge_prefix = "https://raw.githubusercontent.com/morhimi/ha-antigravity-app/badges/"
        for label, text in (("README.md", self.root_readme_text), ("antigravity/README.md", self.app_readme_text)):
            self.assertNotIn("img.shields.io", text, f"Slow dynamic img.shields.io badge left in {label}")
            self.assertIn(f"{badge_prefix}version.svg", text, f"Missing static version badge in {label}")
            self.assertIn(f"{badge_prefix}active-installs.svg", text, f"Missing static installs badge in {label}")
            self.assertIn(f"{badge_prefix}stars.svg", text, f"Missing static stars badge in {label}")
            self.assertIn(f"{badge_prefix}downloads.svg", text, f"Missing static downloads badge in {label}")


if __name__ == "__main__":
    unittest.main()
