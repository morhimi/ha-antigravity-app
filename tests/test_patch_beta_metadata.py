"""Unit tests for scripts/patch_beta_metadata.py."""

from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PATCH_SCRIPT = REPO_ROOT / "scripts" / "patch_beta_metadata.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("patch_beta_metadata", PATCH_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {PATCH_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


patch_mod = _load_module()


class TestPatchBetaMetadata(unittest.TestCase):
    def test_patches_repo_and_app_metadata_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "antigravity").mkdir()
            shutil.copy2(REPO_ROOT / "repository.yaml", root / "repository.yaml")
            shutil.copy2(REPO_ROOT / "antigravity" / "config.yaml", root / "antigravity" / "config.yaml")

            rc = patch_mod.main(["--repo-root", str(root), "--beta-version", "1.10.2-beta.77"])
            self.assertEqual(rc, 0)

            repo_txt = (root / "repository.yaml").read_text(encoding="utf-8")
            cfg_txt = (root / "antigravity" / "config.yaml").read_text(encoding="utf-8")
            self.assertIn("name: Antigravity Home Assistant Apps (Beta)", repo_txt)
            self.assertIn("name: Google Antigravity (Beta)", cfg_txt)
            self.assertIn('version: "1.10.2-beta.77"', cfg_txt)
            self.assertIn("panel_title: Antigravity Beta", cfg_txt)
            self.assertIn("stage: experimental", cfg_txt)
            self.assertIn('  instance_name: "home-assistant-beta"', cfg_txt)

            # Running a second time keeps a single stage: entry and updates version
            patch_mod.patch_beta_metadata(root, "1.10.2-beta.78")
            cfg_txt2 = (root / "antigravity" / "config.yaml").read_text(encoding="utf-8")
            self.assertEqual(cfg_txt2.count("stage: experimental"), 1)
            self.assertIn('version: "1.10.2-beta.78"', cfg_txt2)

    def test_rejects_empty_version_and_missing_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "antigravity").mkdir()
            (root / "repository.yaml").write_text("url: https://example.com\n", encoding="utf-8")
            (root / "antigravity" / "config.yaml").write_text("slug: antigravity\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                patch_mod.patch_beta_metadata(root, "   ")
            with self.assertRaises(ValueError):
                patch_mod.patch_beta_metadata(root, "1.10.2-beta.1")


if __name__ == "__main__":
    unittest.main()
