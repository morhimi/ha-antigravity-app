"""Unit tests for safe SHA-256 bundled defaults sync (`agy-sync-defaults`)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import os
import shutil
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
    def _write_src_bundle(
        self,
        src_dir: Path,
        *,
        rule_text: str = "rule-v1",
        script_text: str = "#!/bin/sh\necho v1\n",
    ) -> None:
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

    def test_clean_three_way_auto_merge_preserves_user_edits_and_exec_bit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            base_text = (
                "#!/bin/sh\n"
                "# line 1\n"
                "# line 2\n"
                "# line 3\n"
                "# line 4\n"
                "# line 5\n"
                "# line 6\n"
                "echo base\n"
            )
            self._write_src_bundle(src, script_text=base_text)
            sync_mod.sync_defaults(src, dst, manifest)

            dst_script = dst / "skills" / "home-assistant-core-admin" / "scripts" / "ha_ws.py"
            user_text = base_text.replace("# line 1", "# user custom line 1")
            dst_script.write_text(user_text, encoding="utf-8")

            bundled_v2 = base_text.replace("echo base", "echo v2\necho upstream-added")
            self._write_src_bundle(src, script_text=bundled_v2)

            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = sync_mod.main(["--src", str(src), "--dst", str(dst), "--manifest", str(manifest)])
            self.assertEqual(rc, 0)
            self.assertIn("merged=1", stdout_buf.getvalue())
            self.assertIn("pending=0", stdout_buf.getvalue())
            self.assertIn("Auto-merged", stderr_buf.getvalue())

            merged_content = dst_script.read_text(encoding="utf-8")
            self.assertIn("# user custom line 1", merged_content)
            self.assertIn("echo upstream-added", merged_content)
            self.assertTrue(dst_script.stat().st_mode & stat.S_IXUSR)
            self.assertFalse((dst / ".bundled-defaults.pending").exists())
            base_copy = dst / ".bundled-defaults.base" / "skills" / "home-assistant-core-admin" / "scripts" / "ha_ws.py"
            self.assertEqual(base_copy.read_text(encoding="utf-8"), bundled_v2)

    def test_conflict_records_pending_and_status_diff_banner_ack_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            rel = "rules/home-assistant-environment.md"
            self._write_src_bundle(src, rule_text="line-a\nshared-v1\nline-z\n")
            sync_mod.sync_defaults(src, dst, manifest)

            target_rule = dst / rel
            target_rule.write_text("line-a\nshared-user\nline-z\n", encoding="utf-8")
            self._write_src_bundle(src, rule_text="line-a\nshared-upstream\nline-z\n")

            res = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res["preserved"], [rel])
            self.assertEqual(res["pending"], [rel])
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "line-a\nshared-user\nline-z\n")

            common_args = ["--src", str(src), "--dst", str(dst), "--manifest", str(manifest)]

            status_out = io.StringIO()
            with redirect_stdout(status_out):
                self.assertEqual(sync_mod.main(["status", *common_args]), 0)
            self.assertIn(rel, status_out.getvalue())
            self.assertIn("conflict", status_out.getvalue())

            banner_out = io.StringIO()
            with redirect_stdout(banner_out):
                self.assertEqual(sync_mod.main(["banner", *common_args]), 0)
            self.assertIn("Defaults Sync :", banner_out.getvalue())
            self.assertIn("1 customized file has upstream updates", banner_out.getvalue())

            diff_out = io.StringIO()
            with redirect_stdout(diff_out):
                self.assertEqual(sync_mod.main(["diff", *common_args]), 0)
            self.assertIn(f"previous-bundled/{rel}", diff_out.getvalue())
            self.assertIn("-shared-v1", diff_out.getvalue())
            self.assertIn("+shared-upstream", diff_out.getvalue())

            ack_out = io.StringIO()
            with redirect_stdout(ack_out):
                self.assertEqual(sync_mod.main(["ack", rel, *common_args]), 0)
            self.assertIn(f"Acknowledged: {rel}", ack_out.getvalue())
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "line-a\nshared-user\nline-z\n")
            self.assertFalse((dst / ".bundled-defaults.pending").exists())

            # Subsequent sync with unchanged bundle preserves silently without re-flagging pending
            res_after = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res_after["preserved"], [rel])
            self.assertEqual(res_after["pending"], [])

            banner_empty = io.StringIO()
            with redirect_stdout(banner_empty):
                self.assertEqual(sync_mod.main(["banner", *common_args]), 0)
            self.assertEqual(banner_empty.getvalue(), "")

    def test_legacy_manifest_without_base_falls_back_then_enables_three_way_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            manifest = dst / ".bundled-defaults.sha256"
            rel = "rules/home-assistant-environment.md"
            v1 = "header\nc1\nc2\nc3\nc4\nc5\nfooter\n"
            self._write_src_bundle(src, rule_text=v1)
            sync_mod.sync_defaults(src, dst, manifest)

            # Simulate legacy upgrade: remove cached base directory and customize local file
            shutil.rmtree(dst / ".bundled-defaults.base")
            target_rule = dst / rel
            target_rule.write_text("header-user\nc1\nc2\nc3\nc4\nc5\nfooter\n", encoding="utf-8")
            v2 = "header\nc1-v2\nc2\nc3\nc4\nc5\nfooter\n"
            self._write_src_bundle(src, rule_text=v2)

            res = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res["pending"], [rel])
            self.assertEqual(target_rule.read_text(encoding="utf-8"), "header-user\nc1\nc2\nc3\nc4\nc5\nfooter\n")

            common_args = ["--src", str(src), "--dst", str(dst), "--manifest", str(manifest)]
            diff_out = io.StringIO()
            with redirect_stdout(diff_out):
                self.assertEqual(sync_mod.main(["diff", *common_args]), 0)
            self.assertIn(f"local/{rel}", diff_out.getvalue())

            ack_out = io.StringIO()
            with redirect_stdout(ack_out):
                self.assertEqual(sync_mod.main(["ack", "--all", *common_args]), 0)
            self.assertIn(f"Acknowledged: {rel}", ack_out.getvalue())

            # Next non-conflicting upstream change now has a cached base and cleanly 3-way merges
            v3 = "header\nc1-v2\nc2\nc3\nc4\nc5\nfooter\nfooter-v3\n"
            self._write_src_bundle(src, rule_text=v3)
            res_v3 = sync_mod.sync_defaults(src, dst, manifest)
            self.assertEqual(res_v3["merged"], [rel])
            self.assertEqual(res_v3["pending"], [])
            merged = target_rule.read_text(encoding="utf-8")
            self.assertIn("header-user", merged)
            self.assertIn("footer-v3", merged)

    def test_diff_and_ack_reject_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "src"
            dst = tmp_path / "dst"
            outside = tmp_path / "outside.md"
            outside.write_text("secret", encoding="utf-8")
            manifest = dst / ".bundled-defaults.sha256"
            self._write_src_bundle(src)
            sync_mod.sync_defaults(src, dst, manifest)

            common_args = ["--src", str(src), "--dst", str(dst), "--manifest", str(manifest)]
            for subcmd in ("diff", "ack"):
                err_buf = io.StringIO()
                with redirect_stderr(err_buf):
                    rc = sync_mod.main([subcmd, "../outside.md", *common_args])
                self.assertNotEqual(rc, 0)
                self.assertIn("Invalid", err_buf.getvalue())
            self.assertEqual(outside.read_text(encoding="utf-8"), "secret")


if __name__ == "__main__":
    unittest.main()
