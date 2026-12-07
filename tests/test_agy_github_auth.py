"""Unit tests for GitHub PAT validation, credential wiring, and HA notifications (`agy-github-auth`)."""

from __future__ import annotations

import datetime as dt
import http.server
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPER_PATH = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-github-auth"


def _load_auth_module():
    loader = importlib.machinery.SourceFileLoader("agy_github_auth", str(HELPER_PATH))
    spec = importlib.util.spec_from_loader("agy_github_auth", loader)
    if spec is None:
        raise RuntimeError(f"Failed to load module spec for {HELPER_PATH}")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


auth_mod = _load_auth_module()


class TestAgyGithubAuth(unittest.TestCase):
    def setUp(self) -> None:
        self.mode = "valid"
        self.exp_header = "2027-01-15 00:00:00 UTC"
        self.ha_calls: list[tuple[str, dict]] = []
        parent = self

        class _MockHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != "/user":
                    self.send_response(404)
                    self.end_headers()
                    return
                mode = parent.mode
                if mode == "valid":
                    body = json.dumps({"login": "octo-ha"}).encode()
                    self.send_response(200)
                    if parent.exp_header:
                        self.send_header("github-authentication-token-expiration", parent.exp_header)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif mode == "forbidden":
                    body = b'{"message":"Resource not accessible by personal access token"}'
                    self.send_response(403)
                    if parent.exp_header:
                        self.send_header("github-authentication-token-expiration", parent.exp_header)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif mode == "invalid":
                    body = b'{"message":"Bad credentials"}'
                    self.send_response(401)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    body = b'{"message":"Service Unavailable"}'
                    self.send_response(503)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode(errors="replace"))
                parent.ha_calls.append((self.path, payload))
                body = b"[]"
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _apply(self, tmp_path: Path, token: str | None, *, now: dt.datetime | None = None) -> dict:
        return auth_mod.apply_token_state(
            token,
            api_url=f"{self.base_url}/user",
            ha_api_url=f"{self.base_url}/core/api",
            supervisor_token="test-supervisor-token",
            status_file=tmp_path / "run" / "github-auth-status.json",
            s6_env_dir=tmp_path / "env",
            gitconfig_file=tmp_path / "data" / ".gitconfig",
            gh_bin="/usr/bin/gh",
            now=now or dt.datetime(2026, 12, 7, 12, 0, 0, tzinfo=dt.UTC),
        )

    def _git_get(self, gitconfig: Path, key: str) -> str | None:
        proc = subprocess.run(
            ["git", "config", "--file", str(gitconfig), "--get", key],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else None

    def test_valid_and_expiring_tokens_configure_env_helper_and_notifications(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 1. Valid token expiring > 7 days away
            self.mode = "valid"
            self.exp_header = "2027-01-15 00:00:00 UTC"
            res = self._apply(tmp_path, "ci-test-github-token")
            self.assertEqual(res["status"], "valid")
            self.assertEqual(res["login"], "octo-ha")

            for name in ("GH_TOKEN", "GITHUB_TOKEN"):
                env_file = tmp_path / "env" / name
                self.assertEqual(env_file.read_text(encoding="utf-8"), "ci-test-github-token")
                self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)

            self.assertEqual(
                self._git_get(tmp_path / "data" / ".gitconfig", "credential.https://github.com.helper"),
                "!/usr/bin/gh auth git-credential",
            )
            status_raw = (tmp_path / "run" / "github-auth-status.json").read_text(encoding="utf-8")
            self.assertNotIn("ci-test-github-token", status_raw)
            self.assertIn("@octo-ha", auth_mod.format_banner_line(res, use_color=False))

            dismissed = [p["notification_id"] for path, p in self.ha_calls if path.endswith("/dismiss")]
            self.assertIn(auth_mod.INVALID_NOTIFICATION_ID, dismissed)
            self.assertIn(auth_mod.EXPIRING_NOTIFICATION_ID, dismissed)
            self.assertFalse(any(path.endswith("/create") for path, _ in self.ha_calls))

            # 2. Expiring within 3 days raises expiring notification and banner suffix
            self.ha_calls.clear()
            self.exp_header = "2026-12-10T18:00:00Z"
            exp_res = self._apply(tmp_path, "ci-test-github-token")
            self.assertEqual(exp_res["expires_in_days"], 3)
            created = [p["notification_id"] for path, p in self.ha_calls if path.endswith("/create")]
            self.assertEqual(created, [auth_mod.EXPIRING_NOTIFICATION_ID])
            self.assertIn("(expires in 3d)", auth_mod.format_banner_line(exp_res, use_color=False))

    def test_403_limited_scope_and_unreachable_preserve_credentials(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self.mode = "forbidden"
            self.exp_header = ""
            res_403 = self._apply(tmp_path, "ci-test-github-token")
            self.assertEqual(res_403["status"], "valid")
            self.assertTrue((tmp_path / "env" / "GH_TOKEN").exists())
            self.assertIn("configured (gh + git HTTPS)", auth_mod.format_banner_line(res_403, use_color=False))
            self.assertFalse(any(path.endswith("/create") for path, _ in self.ha_calls))

            self.ha_calls.clear()
            self.mode = "error"
            res_err = self._apply(tmp_path, "ci-test-github-token")
            self.assertEqual(res_err["status"], "unverified")
            self.assertTrue((tmp_path / "env" / "GH_TOKEN").exists())
            self.assertIn("unverified", auth_mod.format_banner_line(res_err, use_color=False))
            self.assertFalse(any(path.endswith("/create") for path, _ in self.ha_calls))

    def test_401_invalid_and_clear_strip_tokens_preserve_custom_gitconfig_and_notify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            gitconfig = tmp_path / "data" / ".gitconfig"
            gitconfig.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "config", "--file", str(gitconfig), "user.name", "CI Tester"], check=True)

            # Seed valid state first
            self.mode = "valid"
            self._apply(tmp_path, "ci-test-github-token")
            self.assertIsNotNone(self._git_get(gitconfig, "credential.https://github.com.helper"))

            # 401 revokes active tokens + helper, keeps user.name, creates invalid HA notification
            self.ha_calls.clear()
            self.mode = "invalid"
            res_401 = self._apply(tmp_path, "ci-test-github-token")
            self.assertEqual(res_401["status"], "invalid")
            self.assertFalse((tmp_path / "env" / "GH_TOKEN").exists())
            self.assertFalse((tmp_path / "env" / "GITHUB_TOKEN").exists())
            self.assertIsNone(self._git_get(gitconfig, "credential.https://github.com.helper"))
            self.assertEqual(self._git_get(gitconfig, "user.name"), "CI Tester")
            self.assertIn("INVALID / EXPIRED", auth_mod.format_banner_line(res_401, use_color=False))

            created = [p for path, p in self.ha_calls if path.endswith("/create")]
            self.assertEqual(len(created), 1)
            self.assertEqual(created[0]["notification_id"], auth_mod.INVALID_NOTIFICATION_ID)
            self.assertNotIn("ci-test-github-token", created[0]["message"])

            # Clear removes everything & dismisses both notifications
            self.ha_calls.clear()
            res_clear = self._apply(tmp_path, None)
            self.assertEqual(res_clear["status"], "unconfigured")
            self.assertEqual(auth_mod.format_banner_line(res_clear, use_color=False), "")
            dismissed = [p["notification_id"] for path, p in self.ha_calls if path.endswith("/dismiss")]
            self.assertIn(auth_mod.INVALID_NOTIFICATION_ID, dismissed)
            self.assertIn(auth_mod.EXPIRING_NOTIFICATION_ID, dismissed)

    def test_recheck_cli_catches_newly_revoked_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_dir = tmp_path / "env"
            env_dir.mkdir(parents=True, exist_ok=True)
            (env_dir / "GH_TOKEN").write_text("ci-test-github-token", encoding="utf-8")
            (env_dir / "GITHUB_TOKEN").write_text("ci-test-github-token", encoding="utf-8")
            status_file = tmp_path / "run" / "github-auth-status.json"
            gitconfig = tmp_path / "data" / ".gitconfig"

            self.mode = "invalid"
            old_env = os.environ.copy()
            try:
                os.environ["AGY_GITHUB_API_URL"] = f"{self.base_url}/user"
                os.environ["AGY_HA_API_URL"] = f"{self.base_url}/core/api"
                os.environ["SUPERVISOR_TOKEN"] = "test-supervisor-token"
                os.environ["AGY_GITHUB_STATUS_FILE"] = str(status_file)
                os.environ["AGY_S6_ENV_DIR"] = str(env_dir)
                os.environ["AGY_GITCONFIG_FILE"] = str(gitconfig)
                rc = auth_mod.main(["recheck"])
                self.assertEqual(rc, 0)
            finally:
                os.environ.clear()
                os.environ.update(old_env)

            self.assertFalse((env_dir / "GH_TOKEN").exists())
            saved = json.loads(status_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "invalid")
            created = [p["notification_id"] for path, p in self.ha_calls if path.endswith("/create")]
            self.assertEqual(created, [auth_mod.INVALID_NOTIFICATION_ID])


if __name__ == "__main__":
    unittest.main()
