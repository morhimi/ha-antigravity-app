"""
Unit tests for antigravity/rootfs/usr/local/bin/agy-remote-lib.sh.
Verifies binary version/inode tracking, ~/.local/bin/agy promotion, and
hourly manifest-driven upstream updates using a local HTTP server.
"""

import http.server
import json
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIB_SCRIPT = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-remote-lib.sh"


def _write_mock_agy(path: Path, version: str, update_marker: Path | None = None, upgrade_to: str | None = None) -> None:
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'if [ "${1:-}" = "--version" ]; then',
        f'  echo "{version}"',
        "  exit 0",
        "fi",
        'if [ "${1:-}" = "update" ]; then',
    ]
    if update_marker is not None:
        lines.append(f'  echo "called" >> "{update_marker}"')
    if upgrade_to is not None:
        lines.extend(
            [
                (
                    f'  printf \'#!/usr/bin/env bash\\nif [ "${{1:-}}" = "--version" ]; then echo "{upgrade_to}"; fi\\n\' '
                    f'> "{path}.new"'
                ),
                f'  chmod +x "{path}.new"',
                f'  mv -f "{path}.new" "{path}"',
            ]
        )
    lines.extend(["  exit 0", "fi", "exit 0"])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


class TestAgyRemoteLib(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.agy_bin = self.root / "data_bin" / "agy"
        self.agy_symlink = self.root / "local_bin" / "agy"
        self.local_agy = self.root / "home_local_bin" / "agy"
        self.agy_bin.parent.mkdir(parents=True)
        self.agy_symlink.parent.mkdir(parents=True)
        self.local_agy.parent.mkdir(parents=True)
        self.agy_symlink.symlink_to(self.agy_bin)

        self.manifest_version = "1.5.25"
        self.install_version = "1.5.26"
        test_case = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.startswith("/manifests/"):
                    body = json.dumps({"version": test_case.manifest_version}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/install.sh":
                    script = (
                        "#!/usr/bin/env bash\n"
                        "set -euo pipefail\n"
                        'dir=""\n'
                        'while [ "$#" -gt 0 ]; do\n'
                        '  if [ "$1" = "--dir" ]; then dir="$2"; shift 2; else shift; fi\n'
                        "done\n"
                        f'printf \'#!/usr/bin/env bash\\necho "{test_case.install_version}"\\n\' > "$dir/agy"\n'
                        'chmod +x "$dir/agy"\n'
                        'echo "export PATH=\\"$dir:\\$PATH\\"" >> "$HOME/.bashrc"\n'
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(script)))
                    self.end_headers()
                    self.wfile.write(script)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.server_thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.temp_dir.cleanup()

    def _run_lib(self, snippet: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["AGY_BIN"] = str(self.agy_bin)
        env["AGY_SYMLINK"] = str(self.agy_symlink)
        env["LOCAL_AGY_BIN"] = str(self.local_agy)
        env["MANIFEST_BASE_URL"] = f"http://127.0.0.1:{self.port}/manifests"
        env["INSTALL_SCRIPT_URL"] = f"http://127.0.0.1:{self.port}/install.sh"
        cmd = f'set -euo pipefail; source "{LIB_SCRIPT}"; {snippet}'
        return subprocess.run(
            ["bash", "-c", cmd],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=True,
        )

    def test_bin_version_and_inode_id_change_on_atomic_replace(self) -> None:
        _write_mock_agy(self.agy_bin, "1.5.24")
        res1 = self._run_lib('printf "%s|%s" "$(get_bin_version "${AGY_BIN}")" "$(get_bin_id)"')
        ver1, id1 = res1.stdout.strip().split("|", 1)
        self.assertEqual(ver1, "1.5.24")
        self.assertTrue(id1)

        staged = self.root / "staged-agy"
        _write_mock_agy(staged, "1.5.25")
        os.replace(staged, self.agy_bin)
        res2 = self._run_lib('printf "%s|%s" "$(get_bin_version "${AGY_BIN}")" "$(get_bin_id)"')
        ver2, id2 = res2.stdout.strip().split("|", 1)
        self.assertEqual(ver2, "1.5.25")
        self.assertNotEqual(id1, id2)

    def test_sync_local_bin_promotes_newer_and_ignores_older(self) -> None:
        _write_mock_agy(self.agy_bin, "1.5.25")
        _write_mock_agy(self.local_agy, "1.5.24")
        self._run_lib("sync_local_bin")
        res_older = self._run_lib('get_bin_version "${AGY_BIN}"')
        self.assertEqual(res_older.stdout.strip(), "1.5.25")
        self.assertTrue(self.local_agy.exists())

        _write_mock_agy(self.local_agy, "1.5.26")
        self._run_lib("sync_local_bin")
        res_newer = self._run_lib('get_bin_version "${AGY_BIN}"')
        self.assertEqual(res_newer.stdout.strip(), "1.5.26")
        self.assertFalse(self.local_agy.exists())

    def test_check_upstream_update_skips_when_current_and_falls_back_to_install_sh(self) -> None:
        marker = self.root / "update_calls.txt"
        _write_mock_agy(self.agy_bin, "1.5.25", update_marker=marker)
        self.manifest_version = "1.5.25"
        self._run_lib("check_upstream_update")
        self.assertFalse(marker.exists())

        # Newer manifest version triggers `agy update` and falls back to install.sh if still behind
        fake_home = self.root / "real_home"
        fake_home.mkdir()
        fake_bashrc = fake_home / ".bashrc"
        fake_bashrc.write_text("# clean\n", encoding="utf-8")
        self.manifest_version = "1.5.26"
        self.install_version = "1.5.26"
        self._run_lib(f'HOME="{fake_home}" check_upstream_update')
        self.assertTrue(marker.exists())
        res = self._run_lib('get_bin_version "${AGY_BIN}"')
        self.assertEqual(res.stdout.strip(), "1.5.26")
        self.assertEqual(fake_bashrc.read_text(encoding="utf-8"), "# clean\n")


if __name__ == "__main__":
    unittest.main()
