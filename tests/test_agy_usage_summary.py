"""Unit tests for the Ingress banner quota usage helper (`agy-usage-summary`)."""

from __future__ import annotations

import datetime as dt
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPER_PATH = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-usage-summary"


def _load_helper_module():
    loader = importlib.machinery.SourceFileLoader("agy_usage_summary", str(HELPER_PATH))
    spec = importlib.util.spec_from_loader("agy_usage_summary", loader)
    if spec is None:
        raise RuntimeError(f"Failed to load module spec for {HELPER_PATH}")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


usage_mod = _load_helper_module()

SAMPLE_GROUPS = [
    {
        "name": "Gemini Models",
        "buckets": [
            {
                "id": "gemini-weekly",
                "name": "Weekly Limit Remaining",
                "window": "weekly",
                "remaining_fraction": 0.78,
                "reset_time": "2026-12-08T06:14:45Z",
            },
            {
                "id": "gemini-5h",
                "name": "Five Hour Limit Remaining",
                "window": "5h",
                "remaining_fraction": 0.35,
                "reset_time": "2026-12-05T10:14:45Z",
            },
        ],
    },
    {
        "name": "Claude and GPT models",
        "buckets": [
            {
                "id": "3p-weekly",
                "name": "Weekly Limit Remaining",
                "window": "weekly",
                "remaining_fraction": 1.0,
                "reset_time": "1970-01-01T00:00:00Z",
            },
            {
                "id": "3p-5h",
                "name": "Five Hour Limit Remaining",
                "window": "5h",
                "remaining_fraction": 0.12,
                "reset_time": "2026-12-05T09:15:00Z",
            },
        ],
    },
]


class TestAgyUsageSummary(unittest.TestCase):
    def test_format_usage_banner_from_api_and_cli_payloads(self) -> None:
        now = dt.datetime(2026, 12, 5, 9, 0, 0, tzinfo=dt.UTC)
        api_payload = {"status": "ok", "groups": SAMPLE_GROUPS}
        cli_payload = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": SAMPLE_GROUPS}}}

        rendered_api = usage_mod.format_usage_banner(api_payload, now=now, use_color=False)
        rendered_cli = usage_mod.format_usage_banner(cli_payload, now=now, use_color=False)
        self.assertEqual(rendered_api, rendered_cli)

        self.assertIn("Account Usage (Quota Remaining):", rendered_api)
        self.assertIn("Gemini Models", rendered_api)
        self.assertIn("Weekly Limit  [████████████░░░░]  78%  (resets in 2d 21h)", rendered_api)
        self.assertIn("5-Hour Limit  [██████░░░░░░░░░░]  35%  (resets in 1h 14m)", rendered_api)
        self.assertIn("Claude and GPT models", rendered_api)
        self.assertIn("Weekly Limit  [████████████████] 100%  (full)", rendered_api)
        self.assertIn("5-Hour Limit  [██░░░░░░░░░░░░░░]  12%  (resets in 15m)", rendered_api)

    def test_color_thresholds_and_reset_edge_cases(self) -> None:
        now = dt.datetime(2026, 12, 5, 9, 0, 0, tzinfo=dt.UTC)
        payload = {
            "groups": [
                {
                    "name": "Edge Cases",
                    "buckets": [
                        {
                            "id": "high",
                            "name": "Daily Limit Remaining",
                            "window": "daily",
                            "remaining_fraction": 0.85,
                            "reset_time": "2026-12-05T09:00:30Z",
                        },
                        {
                            "id": "mid",
                            "name": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remaining_fraction": 0.40,
                            "reset_time": "2026-12-05T08:59:00Z",
                        },
                        {
                            "id": "low",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.05,
                            "reset_time": "",
                        },
                    ],
                }
            ]
        }
        rendered = usage_mod.format_usage_banner(payload, now=now, use_color=True)
        self.assertIn(usage_mod.ANSI_GREEN, rendered)
        self.assertIn(usage_mod.ANSI_YELLOW, rendered)
        self.assertIn(usage_mod.ANSI_RED, rendered)
        self.assertIn("Daily Limit", rendered)
        self.assertIn("(resets in <1m)", rendered)
        self.assertIn("(resetting soon)", rendered)

    def test_read_api_token_from_app_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = Path(tmp) / "options.json"
            self.assertEqual(usage_mod._read_api_token(options), "")
            options.write_text('{"api_token": null}', encoding="utf-8")
            self.assertEqual(usage_mod._read_api_token(options), "")
            options.write_text('{"api_token": "s3cret"}', encoding="utf-8")
            self.assertEqual(usage_mod._read_api_token(options), "s3cret")

    def test_api_token_is_sent_as_utf8_and_illegal_tokens_fall_back(self) -> None:
        received: list[str] = []

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                # http.server decodes headers as Latin-1, so this restores the bytes on the wire
                received.append(self.headers["Authorization"].encode("latin-1").decode())
                body = json.dumps({"groups": SAMPLE_GROUPS}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        original = usage_mod._read_api_token
        try:
            for token in ("plain", "caf\u00e9", "\u5bc6\u7801"):
                usage_mod._read_api_token = lambda token=token: token
                payload, _ = usage_mod._fetch_from_local_api_with_error(server.server_port)
                self.assertIsNotNone(payload, token)
                self.assertEqual(received[-1], f"Bearer {token}")
            usage_mod._read_api_token = lambda: "line\nbreak"
            self.assertEqual(usage_mod._fetch_from_local_api_with_error(server.server_port), (None, ""))
        finally:
            usage_mod._read_api_token = original
            server.shutdown()
            server.server_close()

    def test_fetch_prefers_local_api_and_falls_back_to_cli(self) -> None:
        api_hits: list[str] = []

        class _UsageHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                api_hits.append(self.path)
                if self.path == "/api/usage":
                    body = json.dumps({"status": "ok", "groups": SAMPLE_GROUPS}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _UsageHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                port_file = tmp_path / "api-port"
                port_file.write_text(f"{server.server_port}\n", encoding="utf-8")

                # 1. Local REST API succeeds without invoking CLI
                payload = usage_mod.fetch_usage_payload(port_file=port_file, agy_bin="/nonexistent/agy")
                self.assertIsNotNone(payload)
                self.assertEqual(api_hits, ["/api/usage"])

                # 2. Missing port file falls back to CLI (even with leading warning text)
                fake_agy = tmp_path / "fake-agy"
                cli_json = json.dumps({"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": SAMPLE_GROUPS}}})
                fake_agy.write_text(
                    "\n".join(
                        [
                            "#!/usr/bin/env bash",
                            "echo 'warning: telemetry disabled'",
                            f"printf '%s\\n' '{cli_json}'",
                            "",
                        ]
                    ),
                    encoding="utf-8",
                )
                os.chmod(fake_agy, stat.S_IRWXU)

                fallback_payload = usage_mod.fetch_usage_payload(
                    port_file=tmp_path / "missing-port",
                    agy_bin=str(fake_agy),
                )
                self.assertIsNotNone(fallback_payload)
                assert fallback_payload is not None
                self.assertEqual(len(usage_mod._extract_groups(fallback_payload)), 2)

                # 3. Both unavailable returns None
                none_payload = usage_mod.fetch_usage_payload(
                    port_file=tmp_path / "missing-port",
                    agy_bin="/nonexistent/agy",
                )
                self.assertIsNone(none_payload)
        finally:
            server.shutdown()
            server.server_close()

    def test_format_usage_error_banner_surfaces_eligibility_and_url(self) -> None:
        raw = (
            "agy usage exited with code 1: Error: Eligibility check failed: "
            "Your current account is not eligible for Antigravity. Verify your account to continue.\n\n"
            "Please verify your account in your browser to continue:\n"
            "https://accounts.google.com/v3/signin/continue?plt=abc123\n"
        )
        rendered = usage_mod.format_usage_error_banner(raw, use_color=False)
        self.assertIn("Eligibility check failed", rendered)
        self.assertNotIn("agy usage exited with code 1:", rendered)
        self.assertIn("https://accounts.google.com/v3/signin/continue?plt=abc123", rendered)
        self.assertEqual(usage_mod.format_usage_error_banner("temporary timeout"), "")


if __name__ == "__main__":
    unittest.main()
