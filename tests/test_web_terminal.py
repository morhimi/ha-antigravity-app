"""Tests for the Ingress-only gate and the persistent tmux session of the web terminal."""

from __future__ import annotations

import json
import os
import re
import shutil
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


def _find_sign_in_url(lines: list[str]) -> str | None:
    """Run terminal.js's link detection on the given screen lines."""
    code = "const m = require(process.argv[1]); console.log(JSON.stringify(m.findSignInUrl(JSON.parse(process.argv[2]))))"
    result = subprocess.run(
        ["node", "-e", code, str(ROOTFS / "etc/antigravity/terminal.js"), json.dumps(lines)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def _sign_in_url(state: str = "s" * 43, redirect: str = "https%3A%2F%2Fantigravity.google%2Foauth-callback") -> str:
    return (
        "https://accounts.google.com/o/oauth2/auth?access_type=offline&client_id=1-abc.apps.googleusercontent.com"
        f"&code_challenge={'c' * 43}&code_challenge_method=S256&prompt=consent&redirect_uri={redirect}"
        f"&response_type=code&scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fflexible-api&state={state}"
    )


class TestWebTerminal(unittest.TestCase):
    def test_gate_adds_the_sign_in_bar_to_the_page(self) -> None:
        conf = (ROOTFS / "etc" / "antigravity" / "nginx.conf").read_text(encoding="utf-8")
        self.assertIn('proxy_set_header Accept-Encoding "";', conf)
        self.assertIn('<script src="terminal.js"></script></head>', conf)
        self.assertIn("alias /etc/antigravity/terminal.js;", conf)
        self.assertIn('name="viewport"', conf)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sign_in_link_is_rejoined_at_any_width(self) -> None:
        url = _sign_in_url()
        rule = "─" * 30
        for width in (20, 38, 40, 43, 80, 102, 124, 500):
            pieces = [url[i:i + width] for i in range(0, len(url), width)]
            with self.subTest(screen="agy", width=width):
                lines = ["Open the URL below in your browser:", rule, *pieces, rule, "", "paste it below:"]
                self.assertEqual(_find_sign_in_url(lines), url)
            with self.subTest(screen="first run", width=width):
                first = ["  " + url[:width - 2], *[url[i:i + width] for i in range(width - 2, len(url), width)]]
                self.assertEqual(_find_sign_in_url([*first, "", "Paste the authorization code:"]), url)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_sign_in_bar_ignores_incomplete_and_foreign_links(self) -> None:
        newest = _sign_in_url(state="n" * 43)
        self.assertEqual(_find_sign_in_url([_sign_in_url(), "", "token exchange failed", newest, ""]), newest)
        pieces = [newest[i:i + 43] for i in range(0, len(newest), 43)]
        self.assertEqual(_find_sign_in_url([*pieces, ""]), newest)
        # Text right below the link must not become part of it
        for text in ("---", "Code:", "root@antigravity:/homeassistant#"):
            with self.subTest(text):
                self.assertEqual(_find_sign_in_url([*pieces, text, ""]), newest)
        for lines in (
            [],
            pieces[:-1],
            [*pieces[:-1], " Antigravity CLI | 0:agy*      1.12.0 | 17:43"],
            ["root@antigravity:/homeassistant# "],
            [_sign_in_url()[:200], ""],
            [_sign_in_url(redirect="https%3A%2F%2Fevil.example%2Foauth-callback"), ""],
            [_sign_in_url(redirect="https%3A%2F%2Fantigravity.google.evil.example%2F"), ""],
            [_sign_in_url().replace("accounts.google.com/", "accounts.google.com.evil.example/"), ""],
        ):
            with self.subTest(lines):
                self.assertIsNone(_find_sign_in_url(lines))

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
