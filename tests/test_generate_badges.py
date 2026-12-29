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
            written = badges_mod.generate_badges(out_dir, version="v1.9.0", installs="9", stars="42", downloads="2805")
            names = sorted(p.name for p in written)
            self.assertEqual(
                names,
                [
                    "aarch64.svg",
                    "active-installs.svg",
                    "amd64.svg",
                    "downloads.svg",
                    "license.svg",
                    "stars.svg",
                    "version.svg",
                ],
            )

            expected_texts = {
                "version.svg": ("version", "v1.9.0"),
                "active-installs.svg": ("active installs", "9"),
                "stars.svg": ("stars", "42"),
                "downloads.svg": ("downloads", "2.8k"),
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

    def test_format_compact_count(self) -> None:
        self.assertEqual(badges_mod.format_compact_count("0"), "0")
        self.assertEqual(badges_mod.format_compact_count("950"), "950")
        self.assertEqual(badges_mod.format_compact_count("1000"), "1k")
        self.assertEqual(badges_mod.format_compact_count("2805"), "2.8k")
        self.assertEqual(badges_mod.format_compact_count("12400"), "12k")
        self.assertEqual(badges_mod.format_compact_count("999499"), "999k")
        self.assertEqual(badges_mod.format_compact_count("999500"), "1M")
        self.assertEqual(badges_mod.format_compact_count("1500000"), "1.5M")
        self.assertEqual(badges_mod.format_compact_count("2.8k"), "2.8k")

    def test_xml_escaping_and_preserving_existing_dynamic_badges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            badges_mod.generate_badges(out_dir, version="v1.9.0", installs="9", stars="0", downloads="2805")
            installs_file = out_dir / "active-installs.svg"
            stars_file = out_dir / "stars.svg"
            downloads_file = out_dir / "downloads.svg"
            original_installs = installs_file.read_text(encoding="utf-8")
            original_stars = stars_file.read_text(encoding="utf-8")
            original_downloads = downloads_file.read_text(encoding="utf-8")
            self.assertEqual(ET.fromstring(original_stars).attrib["aria-label"], "stars: 0")
            self.assertEqual(ET.fromstring(original_downloads).attrib["aria-label"], "downloads: 2.8k")

            rc = badges_mod.main(["--out-dir", str(out_dir), "--version", "v1.9.1&<test>"])
            self.assertEqual(rc, 0)
            self.assertEqual(installs_file.read_text(encoding="utf-8"), original_installs)
            self.assertEqual(stars_file.read_text(encoding="utf-8"), original_stars)
            self.assertEqual(downloads_file.read_text(encoding="utf-8"), original_downloads)

            version_raw = (out_dir / "version.svg").read_text(encoding="utf-8")
            root = ET.fromstring(version_raw)
            self.assertEqual(root.attrib["aria-label"], "version: v1.9.1&<test>")

    def test_history_csv_deduplicates_same_day_and_appends_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            history = out_dir / "history.csv"

            # Initial snapshot creates header + row
            rc1 = badges_mod.main([
                "--out-dir", str(out_dir),
                "--version", "v1.11.0",
                "--installs", "33",
                "--stars", "4",
                "--downloads", "2805",
                "--history", str(history),
                "--timestamp", "2026-12-29T06:30:00Z",
            ])
            self.assertEqual(rc1, 0)

            # Identical metrics on the same UTC date are skipped
            rc2 = badges_mod.main([
                "--out-dir", str(out_dir),
                "--version", "v1.11.0",
                "--installs", "33",
                "--stars", "4",
                "--downloads", "2805",
                "--history", str(history),
                "--timestamp", "2026-12-29T18:30:00Z",
            ])
            self.assertEqual(rc2, 0)

            # Metric change on same UTC date appends a row
            rc3 = badges_mod.main([
                "--out-dir", str(out_dir),
                "--version", "v1.11.0",
                "--installs", "33",
                "--stars", "4",
                "--downloads", "2840",
                "--history", str(history),
                "--timestamp", "2026-12-29T19:00:00Z",
            ])
            self.assertEqual(rc3, 0)

            # Identical metrics on a new UTC date append a daily snapshot
            rc4 = badges_mod.main([
                "--out-dir", str(out_dir),
                "--version", "v1.11.0",
                "--installs", "33",
                "--stars", "4",
                "--downloads", "2840",
                "--history", str(history),
                "--timestamp", "2026-12-30T06:30:00Z",
            ])
            self.assertEqual(rc4, 0)

            lines = history.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                lines,
                [
                    "timestamp_utc,version,installs,stars,downloads",
                    "2026-12-29T06:30:00Z,v1.11.0,33,4,2805",
                    "2026-12-29T19:00:00Z,v1.11.0,33,4,2840",
                    "2026-12-30T06:30:00Z,v1.11.0,33,4,2840",
                ],
            )


if __name__ == "__main__":
    unittest.main()
