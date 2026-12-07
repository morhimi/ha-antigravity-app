"""Unit tests for safe SHA-256 bundled defaults sync (`agy-sync-defaults`)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPER_PATH = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-sync-defaults"


def _load_sync_module():
    loader = importlib.machinery.SourceFileLoader("agy_sync_defaults", str(HELPER_PATH))
    spec = importlib.util.spec_from_loader("agy_sync_defaults", loader)
    if spec is None:
        raise RuntimeError(f"Failed to load module spec for {HELPER_PATH}")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


sync_mod = _load_sync_module()


class TestAgySyncDefaults(unittest.TestCase):
    def _write_src_bundle(self, src_dir: Path, *, rule_text: str = "rule-v1", script_text: str = "#!/bin/sh\necho v1\n") -> None:
        rule = src_dir / "rules" / "home-assistant-environment.md"
        skill_md = src_dir / "skills" / "home-assistant-core-admin" / "SKILL.md"
        script = src_dir / "skills" / "home-assistant-core-admin" / "scripts" / "ha_ws.py"
        rule.parent.mkdir(parents=True, exist_ok=True)
        script.parent.mkdir(parents=True, exist_ok=True)
        rule.write_text(rule_text, encoding="utf-8")
        skill_md.write_text("skill-v1", encoding="utf-8")
        script.write_text(script_text, encoding="utf-8")
        os.chmod(script, 0o755)

    def test_fresh_install_unchanged_and_unmodified_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            self._write_src_bundle(src)

            # 1. Fresh install copies all files + executable bit and creates manifest
            res1 = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(len(res1["installed"]), 3)
            self.assertEqual(res1["preserved"], [])
            self.assertTrue(manifest.is_file())
            dst_script = dst / "skills" / "home-assistant-core-admin" / "scripts" / "ha_ws.py"
            self.assertTrue(dst_script.stat().st_mode & stat.S_IXUSR)

            # 2. Second run without changes is a no-op (unchanged)
            res2 = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(len(res2["unchanged"]), 3)
            self.assertEqual(res2["installed"], [])
            self.assertEqual(res2["updated"], [])

            # 3. Bundled upgrade updates unmodified files
            self._write_src_bundle(src, rule_text="rule-v2", script_text="#!/bin/sh\necho v2\n")
            res3 = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(
                sorted(res3["updated"]),
                [
                    "rules/home-assistant-environment.md",
                    "skills/home-assistant-core-admin/scripts/ha_ws.py",
                ],
            )
            self.assertEqual((dst / "rules" / "home-assistant-environment.md").read_text(encoding="utf-8"), "rule-v2")
            self.assertIn("echo v2", dst_script.read_text(encoding="utf-8"))

    def test_user_modifications_and_custom_files_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            self._write_src_bundle(src, rule_text="rule-v1")

            # Seed initial bundle + user custom rule/skill + pre-existing colliding skill file
            user_rule = dst / "rules" / "my-custom-rule.md"
            user_rule.parent.mkdir(parents=True, exist_ok=True)
            user_rule.write_text("custom-user-rule", encoding="utf-8")
            user_skill = dst / "skills" / "my-custom-skill" / "SKILL.md"
            user_skill.parent.mkdir(parents=True, exist_ok=True)
            user_skill.write_text("custom-user-skill", encoding="utf-8")

            sync_mod.sync_defaults(src, dst, manifest)

            # User customizes the bundled rule
            target_rule = dst / "rules" / "home-assistant-environment.md"
            target_rule.write_text("user-customized-rule", encoding="utf-8")

            # App upgrades bundle to v2
            self._write_src_bundle(src, rule_text="rule-v2", script_text="#!/bin/sh\necho v2\n")
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = sync_mod.main(["--src", str(src), "--dst", str(dst), "--manifest", str(manifest)])
            self.assertEqual(rc, 0)

            self.assertIn("updated=1", stdout_buf.getvalue())
            self.assertIn("preserved=1", stdout_buf.getvalue())
            self.assertIn("rules/home-assistant-environment.md", stderr_buf.getvalue())

            # Modified rule was NOT clobbered; user custom rule/skill remain untouched
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "user-customized-rule")
            self.assertEqual(user_rule.read_text(encoding="utf-8"), "custom-user-rule")
            self.assertEqual(user_skill.read_text(encoding="utf-8"), "custom-user-skill")

            # Subsequent v3 upgrade still preserves the customized file
            self._write_src_bundle(src, rule_text="rule-v3")
            res_v3 = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res_v3["preserved"], ["rules/home-assistant-environment.md"])
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "user-customized-rule")

    def test_preexisting_user_file_without_manifest_entry_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            self._write_src_bundle(src, rule_text="rule-v1")

            target_rule = dst / "rules" / "home-assistant-environment.md"
            target_rule.parent.mkdir(parents=True, exist_ok=True)
            target_rule.write_text("handcrafted-before-upgrade", encoding="utf-8")

            res = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res["preserved"], ["rules/home-assistant-environment.md"])
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "handcrafted-before-upgrade")


if __name__ == "__main__":
    unittest.main()
