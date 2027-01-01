"""Unit tests for init-antigravity.sh PATH healing and agy-welcome auth helpers."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INIT_SCRIPT = REPO_ROOT / "antigravity" / "rootfs" / "etc" / "s6-overlay" / "scripts" / "init-antigravity.sh"
APPLY_MODE_SCRIPT = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-apply-mode"
WELCOME_SCRIPT = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-welcome"


def _extract_rc_heal_block() -> str:
    text = INIT_SCRIPT.read_text(encoding="utf-8")
    start_marker = "# Heal any stale PATH lines previously injected by `agy install --dir` into shell rc files"
    end_marker = "cat << 'EOF' > /etc/profile.d/antigravity.sh"
    start = text.index(start_marker)
    end = text.index(end_marker)
    return text[start:end].strip()


def _extract_is_signed_in_func() -> str:
    text = WELCOME_SCRIPT.read_text(encoding="utf-8")
    start = text.index("is_signed_in() {")
    end = text.index("\nprint_banner() {", start)
    return text[start:end].strip()


class TestInitAndWelcome(unittest.TestCase):
    def test_init_rc_heal_strips_stale_install_paths_and_preserves_user_lines(self) -> None:
        heal_block = _extract_rc_heal_block()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            bashrc = home / ".bashrc"
            profile = home / ".profile"
            bashrc.write_text(
                "# user header\n"
                'export PATH="/tmp/agy-update-stage:$PATH"\n'
                'export PATH="/opt/antigravity/bin:$PATH"\n'
                "alias ll='ls -la'\n",
                encoding="utf-8",
            )
            profile.write_text(
                'export PATH="/opt/antigravity/bin:$PATH"\n'
                "export EDITOR=nano\n",
                encoding="utf-8",
            )
            adapted = heal_block.replace("/root/", f"{home}/")
            subprocess.run(["bash", "-euo", "pipefail", "-c", adapted], check=True)

            self.assertEqual(bashrc.read_text(encoding="utf-8"), "# user header\nalias ll='ls -la'\n")
            self.assertEqual(profile.read_text(encoding="utf-8"), "export EDITOR=nano\n")

    def test_welcome_is_signed_in_uses_login_status_and_state_file_fallback(self) -> None:
        func_def = _extract_is_signed_in_func()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_agy = root / "agy"
            state_file = root / "antigravity_state.pbtxt"

            # 1. Newer CLI supporting `login --status` -> exit 0 means signed in
            mock_agy.write_text(
                "#!/usr/bin/env bash\n"
                'if [ "${1:-} ${2:-}" = "login --help" ]; then exit 0; fi\n'
                'if [ "${1:-} ${2:-}" = "login --status" ]; then exit 0; fi\n'
                "exit 1\n",
                encoding="utf-8",
            )
            os.chmod(mock_agy, stat.S_IRWXU)
            adapted = (
                func_def.replace("/usr/local/bin/agy", str(mock_agy))
                .replace("/data/.gemini/antigravity-cli/antigravity_state.pbtxt", str(state_file))
            )
            res = subprocess.run(
                ["bash", "-c", f"{adapted}\nis_signed_in"],
                env={"PATH": os.environ["PATH"]},
                check=False,
            )
            self.assertEqual(res.returncode, 0)

            # 2. Newer CLI returning exit 1 for `login --status` -> signed out even if state file exists
            state_file.write_text("stale", encoding="utf-8")
            mock_agy.write_text(
                "#!/usr/bin/env bash\n"
                'if [ "${1:-} ${2:-}" = "login --help" ]; then exit 0; fi\n'
                'if [ "${1:-} ${2:-}" = "login --status" ]; then exit 1; fi\n'
                "exit 1\n",
                encoding="utf-8",
            )
            os.chmod(mock_agy, stat.S_IRWXU)
            res_out = subprocess.run(
                ["bash", "-c", f"{adapted}\nis_signed_in"],
                env={"PATH": os.environ["PATH"]},
                check=False,
            )
            self.assertNotEqual(res_out.returncode, 0)

            # 3. Older CLI without `login` subcommand falls back to state file
            mock_agy.write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
            os.chmod(mock_agy, stat.S_IRWXU)
            res_fb = subprocess.run(
                ["bash", "-c", f"{adapted}\nis_signed_in"],
                env={"PATH": os.environ["PATH"]},
                check=False,
            )
            self.assertEqual(res_fb.returncode, 0)

    def test_apply_mode_writes_only_agent_modes_agy_accepts(self) -> None:
        script = APPLY_MODE_SCRIPT.read_text(encoding="utf-8")
        expected = {"turbo": "auto", "auto": "auto", "default": None, "request_review": None}
        for mode, agent_mode in expected.items():
            with self.subTest(mode), tempfile.TemporaryDirectory() as tmp:
                settings = Path(tmp) / ".gemini" / "antigravity-cli" / "settings.json"
                settings.parent.mkdir(parents=True)
                # Releases before 1.12.0 saved these two, and agy rejects or ignores them
                settings.write_text('{"agentMode": "default", "permissionPreset": "Default", "theme": "dark"}', encoding="utf-8")
                subprocess.run(
                    ["bash", "-c", script.replace("/data/", f"{tmp}/"), "agy-apply-mode", mode, "/homeassistant"],
                    check=True,
                )
                saved = json.loads(settings.read_text(encoding="utf-8"))
                self.assertEqual(saved.get("agentMode"), agent_mode)
                self.assertEqual("agentMode" in saved, agent_mode is not None)
                self.assertNotIn("permissionPreset", saved)
                self.assertEqual(saved["theme"], "dark")


if __name__ == "__main__":
    unittest.main()
