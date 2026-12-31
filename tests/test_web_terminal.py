"""Tests for the Ingress-only gate and the persistent tmux session of the web terminal."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ROOTFS = REPO_ROOT / "antigravity" / "rootfs"
TERMINAL_SCRIPT = ROOTFS / "usr" / "local" / "bin" / "agy-terminal"


def _run_terminal(session_exists: bool) -> list[str]:
    """Run agy-terminal with stubbed tmux and agy-welcome and return the commands it ran."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        log = root / "calls.txt"
        tmux_exit = 0 if session_exists else 1
        stubs = {
            "tmux": f'echo "tmux $*" >> "{log}"\n[ "$1" != "has-session" ] || exit {tmux_exit}\n',
            "agy-welcome": f'echo "agy-welcome $*" >> "{log}"\n',
        }
        for name, body in stubs.items():
            stub = root / name
            stub.write_text(f"#!/usr/bin/env bash\n{body}", encoding="utf-8")
            stub.chmod(0o755)
        script = TERMINAL_SCRIPT.read_text(encoding="utf-8")
        script = script.replace("/usr/local/bin/agy-welcome", str(root / "agy-welcome"))
        script = script.replace('export PATH="', f'export PATH="{root}:')
        subprocess.run(["bash", "-c", script], check=True, cwd=root, env={"PATH": os.environ["PATH"]})
        return log.read_text(encoding="utf-8").splitlines()


class TestWebTerminal(unittest.TestCase):
    def test_gate_admits_only_ingress_and_loopback(self) -> None:
        conf = (ROOTFS / "etc" / "antigravity" / "nginx.conf").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^\s+(allow|deny) ([^;]+);", conf, re.MULTILINE), [
            ("allow", "172.30.32.2"),
            ("allow", "127.0.0.1"),
            ("deny", "all"),
        ])
        ttyd_run = (ROOTFS / "etc/s6-overlay/s6-rc.d/ttyd/run").read_text(encoding="utf-8")
        self.assertIn("--interface 127.0.0.1", ttyd_run)
        self.assertIn("--port 7681", ttyd_run)
        self.assertIn("proxy_pass http://127.0.0.1:7681;", conf)

    def test_first_tab_signs_in_before_starting_tmux(self) -> None:
        calls = _run_terminal(session_exists=False)
        self.assertEqual(calls[0], "tmux has-session -t =antigravity")
        self.assertEqual(calls[1], "agy-welcome --ensure-signed-in")
        self.assertTrue(calls[2].startswith("tmux -u new-session -A -s antigravity "), calls[2])

    def test_later_tabs_reattach_without_signing_in_again(self) -> None:
        calls = _run_terminal(session_exists=True)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1].startswith("tmux -u new-session -A -s antigravity "), calls[1])


if __name__ == "__main__":
    unittest.main()
