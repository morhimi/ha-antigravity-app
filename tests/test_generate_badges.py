"""Unit tests for static SVG badge generation (`scripts/generate_badges.py`)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BADGES_SCRIPT = REPO_ROOT / "scripts" / "generate_badges.py"


def _load_badges_module():
    spec = importlib.util.spec_from_file_location("generate_badges", BADGES_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {BADGES_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


badges_mod = _load_badges_module()


class TestGenerateBadges(unittest.TestCase):
    def test_generates_valid_svg_xml_for_all_badges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            written = badges_mod.generate_badges(out_dir, version="v1.9.0", installs="9", stars="42")
            names = sorted(p.name for p in written)
            self.assertEqual(
                names,
                ["aarch64.svg", "active-installs.svg", "amd64.svg", "license.svg", "stars.svg", "version.svg"],
            )

            expected_texts = {
                "version.svg": ("version", "v1.9.0"),
                "active-installs.svg": ("active installs", "9"),
                "stars.svg": ("stars", "42"),
                "license.svg": ("license", "MIT"),
                "amd64.svg": ("amd64", "yes"),
                "aarch64.svg": ("aarch64", "yes"),
            }
            for filename, (label, msg) in expected_texts.items():
                raw = (out_dir / filename).read_text(encoding="utf-8")
                root = ET.fromstring(raw)
                self.assertEqual(root.attrib["aria-label"], f"{label}: {msg}")
                self.assertIn(label, raw)
                self.assertIn(msg, raw)

    def test_xml_escaping_and_preserving_existing_dynamic_badges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            badges_mod.generate_badges(out_dir, version="v1.9.0", installs="9", stars="0")
            installs_file = out_dir / "active-installs.svg"
            stars_file = out_dir / "stars.svg"
            original_installs = installs_file.read_text(encoding="utf-8")
            original_stars = stars_file.read_text(encoding="utf-8")
            self.assertEqual(ET.fromstring(original_stars).attrib["aria-label"], "stars: 0")

            rc = badges_mod.main(["--out-dir", str(out_dir), "--version", "v1.9.1&<test>"])
            self.assertEqual(rc, 0)
            self.assertEqual(installs_file.read_text(encoding="utf-8"), original_installs)
            self.assertEqual(stars_file.read_text(encoding="utf-8"), original_stars)

            version_raw = (out_dir / "version.svg").read_text(encoding="utf-8")
            root = ET.fromstring(version_raw)
            self.assertEqual(root.attrib["aria-label"], "version: v1.9.1&<test>")


if __name__ == "__main__":
    unittest.main()
