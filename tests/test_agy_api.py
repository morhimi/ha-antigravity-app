"""
Unit and HTTP integration tests for antigravity/rootfs/usr/local/bin/agy-api-server.py.
Runs entirely using the Python standard library (unittest + asyncio + urllib).
"""

import asyncio
import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = REPO_ROOT / "antigravity" / "rootfs" / "usr" / "local" / "bin" / "agy-api-server.py"


def _encode_varint(val: int) -> bytes:
    out = bytearray()
    while True:
        byte = val & 0x7F
        val >>= 7
        if val:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_proto_entry(cid: str, summary: str = "summary") -> bytes:
    cid_bytes = cid.encode("utf-8")
    sum_bytes = summary.encode("utf-8")
    inner = (
        b"\x0a" + _encode_varint(len(cid_bytes)) + cid_bytes
        + b"\x12" + _encode_varint(len(sum_bytes)) + sum_bytes
    )
    return b"\x0a" + _encode_varint(len(inner)) + inner


def load_server_module():
    spec = importlib.util.spec_from_file_location("agy_api_server", SERVER_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestAgyApiServer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.media_dir = self.temp_path / "media"
        self.media_dir.mkdir()
        self.cli_data_dir = self.temp_path / "cli_data"
        self.cli_data_dir.mkdir()
        self.state_file = self.cli_data_dir / "antigravity_state.pbtxt"
        self.github_status_file = self.temp_path / "github-auth-status.json"
        self.mock_agy = self.temp_path / "mock-agy"

        self.received_events: list[tuple[str, str, dict]] = []
        self.event_received = asyncio.Event()

        # Mock Home Assistant Supervisor event sink for async callback testing
        async def _handle_ha_event(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            req_line = (await reader.readline()).decode("utf-8", errors="replace").strip()
            path = req_line.split()[1] if len(req_line.split()) >= 2 else ""
            headers: dict[str, str] = {}
            while True:
                hline = await reader.readline()
                if hline in (b"\r\n", b"\n", b""):
                    break
                if b":" in hline:
                    k, v = hline.decode("utf-8", errors="replace").split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            length = int(headers.get("content-length", "0"))
            raw_body = await reader.readexactly(length) if length > 0 else b"{}"
            self.received_events.append((path, headers.get("authorization", ""), json.loads(raw_body.decode())))
            self.event_received.set()
            resp_body = b'{"message":"Event fired."}'
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(resp_body)}\r\nConnection: close\r\n\r\n".encode()
                + resp_body
            )
            await writer.drain()
            writer.close()

        self.ha_server = await asyncio.start_server(_handle_ha_event, "127.0.0.1", 0)
        ha_port = self.ha_server.sockets[0].getsockname()[1]

        self.mock_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, pathlib, sys, time\n"
            "args = sys.argv[1:]\n"
            "if args == ['--version']:\n"
            "    print('1.5.25')\n"
            "    sys.exit(0)\n"
            "if args == ['login', '--status']:\n"
            "    state_file = os.environ.get('AGY_STATE_FILE', '')\n"
            "    if state_file and os.path.exists(state_file):\n"
            "        print('Signed in as test@example.com (Google OAuth).')\n"
            "        sys.exit(0)\n"
            "    print('Not signed in.')\n"
            "    sys.exit(1)\n"
            "if args[:2] == ['usage', '--json']:\n"
            "    ws = pathlib.Path(os.environ['AGY_WORKSPACE'])\n"
            "    cnt_file = ws / 'usage_calls.txt'\n"
            "    cnt = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1\n"
            "    cnt_file.write_text(str(cnt))\n"
            "    if (ws / 'fail_usage').exists():\n"
            "        sys.stderr.write('not signed in\\n')\n"
            "        sys.exit(1)\n"
            "    print(json.dumps({\n"
            "        'status': 'SUCCESS',\n"
            "        'response': f'call-{cnt}',\n"
            "        'command': {'name': 'usage', 'data': {'groups': [{'name': 'Gemini Models', 'buckets': [\n"
            "            {'id': 'gemini-5h', 'name': 'Five Hour Limit Remaining', 'window': '5h',\n"
            "             'remaining_fraction': 0.9012, 'reset_time': '2026-12-05T10:14:45Z'},\n"
            "            {'id': 'gemini-weekly', 'name': 'Weekly Limit Remaining', 'window': 'weekly',\n"
            "             'remaining_fraction': 0.82, 'reset_time': '2026-12-08T06:14:45Z'},\n"
            "        ]}]}},\n"
            "    }))\n"
            "    sys.exit(0)\n"
            "if args[:2] == ['conversations', 'clean']:\n"
            "    with open(pathlib.Path(os.environ['AGY_WORKSPACE']) / 'clean_calls.txt', 'a') as fh:\n"
            "        fh.write(' '.join(args) + '\\n')\n"
            "    sys.exit(0)\n"
            "if args[:2] == ['conversations', 'compact']:\n"
            "    print('compacted:' + ' '.join(args[2:]))\n"
            "    sys.exit(0)\n"
            "prompt = args[args.index('-p') + 1] if '-p' in args else ''\n"
            "if 'SIMULATE_CONV_NOT_FOUND' in prompt:\n"
            "    cid = args[args.index('--conversation') + 1] if '--conversation' in args else 'missing'\n"
            "    sys.stderr.write(f'conversation \"{cid}\" not found\\n')\n"
            "    sys.exit(1)\n"
            "if 'SIMULATE_CHILD' in prompt:\n"
            "    import subprocess\n"
            "    child = subprocess.Popen(['sleep', '60'])\n"
            "    (pathlib.Path(os.environ['AGY_WORKSPACE']) / 'child.pid').write_text(str(child.pid))\n"
            "    child.wait()\n"
            "if 'SIMULATE_DENIED' in prompt:\n"
            "    partial = 'PARTIAL' in prompt\n"
            "    sys.stderr.write(('' if partial else 'agy: no output produced \u2014 ') + 'a tool required the \"command\" '\n"
            "        'permission that headless mode cannot prompt for, so it was auto-denied. Add an allow-rule\\n')\n"
            "    print(json.dumps({'response': 'partial answer' if partial else ''}))\n"
            "    sys.exit(0)\n"
            "if 'SIMULATE_STUBBORN' in prompt:\n"
            "    import signal\n"
            "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "    (pathlib.Path(os.environ['AGY_WORKSPACE']) / 'child.pid').write_text(str(os.getpid()))\n"
            "    time.sleep(60)\n"
            "if 'SIMULATE_SLOW' in prompt:\n"
            "    with open(pathlib.Path(os.environ['AGY_WORKSPACE']) / 'slow_starts.txt', 'a') as fh:\n"
            "        fh.write(prompt + '\\n')\n"
            "    time.sleep(1.2)\n"
            "if 'SIMULATE_TIMEOUT' in prompt:\n"
            "    time.sleep(5)\n"
            "if 'SIMULATE_BACKGROUND_TIMEOUT' in prompt:\n"
            "    sys.stderr.write(\n"
            "        'root agent idle; waiting up to 15s for 1 background task(s)\\n'\n"
            "        '[agy] print timeout after 15s with 1 background task(s) still running; terminating them\\n'\n"
            "        'AGY_ERROR: {\"status\":\"DEADLINE_EXCEEDED\",\"retryable\":false,\"reason\":\"print_timeout\"}\\n'\n"
            "    )\n"
            "    sys.exit(3)\n"
            "if 'SIMULATE_PRINT_TIMEOUT' in prompt:\n"
            "    import uuid\n"
            "    cid = str(uuid.uuid4())\n"
            "    base = pathlib.Path(os.environ['AGY_CLI_DATA_DIR'])\n"
            "    (base / 'conversations').mkdir(parents=True, exist_ok=True)\n"
            "    (base / 'conversations' / f'{cid}.db').write_text('data')\n"
            "    print(json.dumps({'conversation_id': cid, 'status': 'error'}))\n"
            "    sys.stderr.write('print-timeout deadline exceeded\\n')\n"
            "    sys.exit(1)\n"
            "if 'SIMULATE_FAIL' in prompt:\n"
            "    sys.stderr.write('simulated agy cli failure\\n')\n"
            "    sys.exit(2)\n"
            "if 'SIMULATE_RAW_TEXT' in prompt:\n"
            "    print('raw non-json cli output')\n"
            "    sys.exit(0)\n"
            "if 'SIMULATE_PREFIX_NOISE' in prompt:\n"
            "    print('Warning: experimental flag enabled')\n"
            "    print(json.dumps({'response': 'clean response after banner', 'usage': {'tokens': 7}}))\n"
            "    sys.exit(0)\n"
            "if 'SIMULATE_CONCURRENCY' in prompt:\n"
            "    active_dir = pathlib.Path(os.environ['AGY_WORKSPACE']) / 'active_procs'\n"
            "    active_dir.mkdir(exist_ok=True)\n"
            "    marker = active_dir / str(os.getpid())\n"
            "    marker.write_text('1')\n"
            "    time.sleep(0.15)\n"
            "    current_active = len(list(active_dir.iterdir()))\n"
            "    time.sleep(0.15)\n"
            "    marker.unlink(missing_ok=True)\n"
            "    print(json.dumps({'response': str(current_active)}))\n"
            "    sys.exit(0)\n"
            "if 'SIMULATE_STRUCTURED_FALLBACK' in prompt:\n"
            "    print(json.dumps({'response': json.dumps({'person_detected': True})}))\n"
            "    sys.exit(0)\n"
            "if 'SIMULATE_EPHEMERAL_ARTIFACTS' in prompt:\n"
            "    import sqlite3, uuid\n"
            "    cid = args[args.index('--conversation') + 1] if '--conversation' in args else str(uuid.uuid4())\n"
            "    base = pathlib.Path(os.environ['AGY_CLI_DATA_DIR'])\n"
            "    for sub in ('conversations', 'brain', 'annotations'):\n"
            "        (base / sub).mkdir(parents=True, exist_ok=True)\n"
            "    for suf in ('.db', '.db-wal', '.db-shm'):\n"
            "        (base / 'conversations' / f'{cid}{suf}').write_text('data')\n"
            "    (base / 'brain' / cid).mkdir(parents=True, exist_ok=True)\n"
            "    (base / 'brain' / cid / 'notes.md').write_text('artifact')\n"
            "    (base / 'annotations' / f'{cid}.pbtxt').write_text('ann')\n"
            "    conn = sqlite3.connect(str(base / 'conversation_summaries.db'))\n"
            "    conn.execute('CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id TEXT, title TEXT)')\n"
            "    conn.execute('CREATE TABLE IF NOT EXISTS conversations_fts (conversation_id TEXT, body TEXT)')\n"
            "    conn.execute(\n"
            "        'CREATE TABLE IF NOT EXISTS conversation_parents (conversation_id TEXT, parent_id TEXT)'\n"
            "    )\n"
            "    conn.execute('INSERT INTO conversation_summaries VALUES (?, ?)', (cid, 'title'))\n"
            "    conn.execute('INSERT INTO conversations_fts VALUES (?, ?)', (cid, 'body'))\n"
            "    conn.execute('INSERT INTO conversation_parents VALUES (?, ?)', (cid, ''))\n"
            "    conn.commit()\n"
            "    conn.close()\n"
            "    cid_b = cid.encode('utf-8')\n"
            "    inner = b'\\x0a' + bytes([len(cid_b)]) + cid_b + b'\\x12\\x03sum'\n"
            "    pb_entry = b'\\x0a' + bytes([len(inner)]) + inner\n"
            "    for pb_name in ('jetbox_summaries_proto.pb', 'agyhub_summaries_proto.pb'):\n"
            "        with open(base / pb_name, 'ab') as pb_fh:\n"
            "            pb_fh.write(pb_entry)\n"
            "    print(json.dumps({'conversation_id': cid, 'response': 'artifact-ok'}))\n"
            "    sys.exit(0)\n"
            "payload = {\n"
            "    'conversation_id': 'conv-test-123',\n"
            "    'response': json.dumps({'args': args, 'prompt': prompt}),\n"
            "    'usage': {'input_tokens': 120, 'output_tokens': 45},\n"
            "}\n"
            "if '--json-schema' in args:\n"
            "    payload['structured_output'] = {'person_detected': True, 'count': 2}\n"
            "print(json.dumps(payload))\n",
            encoding="utf-8",
        )
        self.mock_agy.chmod(self.mock_agy.stat().st_mode | stat.S_IEXEC)

        os.environ["AGY_BIN"] = str(self.mock_agy)
        os.environ["AGY_PERMISSION_MODE"] = "turbo"
        os.environ["AGY_WORKSPACE"] = str(self.temp_path)
        os.environ["AGY_MEDIA_DIR"] = str(self.media_dir)
        os.environ["AGY_STATE_FILE"] = str(self.state_file)
        os.environ["AGY_GITHUB_STATUS_FILE"] = str(self.github_status_file)
        os.environ["AGY_CLI_DATA_DIR"] = str(self.cli_data_dir)
        os.environ["AGY_DEFAULT_EPHEMERAL"] = "true"
        os.environ["AGY_HA_API_URL"] = f"http://127.0.0.1:{ha_port}/api"
        os.environ["SUPERVISOR_TOKEN"] = "test-supervisor-token"
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ["AGY_DEFAULT_MODEL"] = "gemini-helium-low"
        os.environ["AGY_DEFAULT_TIMEOUT"] = "180"
        os.environ["AGY_MAX_BODY_BYTES"] = "2048"
        os.environ["AGY_HTTP_READ_TIMEOUT"] = "1.0"

        self.srv_mod = load_server_module()
        self.handler = self.srv_mod.AgyApiServer()
        self.server = await asyncio.start_server(self.handler.handle_client, "127.0.0.1", 0)
        sockets = self.server.sockets
        assert sockets
        self.port = sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{self.port}"

    async def asyncTearDown(self) -> None:
        self.server.close()
        await self.server.wait_closed()
        self.ha_server.close()
        await self.ha_server.wait_closed()
        self.temp_dir.cleanup()

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict | list | str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        def _sync_req() -> tuple[int, dict]:
            if isinstance(payload, str):
                data = payload.encode("utf-8")
                headers = {"Content-Type": "application/json"}
            elif payload is not None:
                data = json.dumps(payload).encode("utf-8")
                headers = {"Content-Type": "application/json"}
            else:
                data = None
                headers = {}
            headers.update(extra_headers or {})
            req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                try:
                    return err.code, json.loads(err.read().decode("utf-8"))
                finally:
                    err.close()

        return await asyncio.to_thread(_sync_req)

    async def _raw_http(self, raw_bytes: bytes, close_writer_early: bool = True) -> tuple[int, dict]:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(raw_bytes)
        await writer.drain()
        if close_writer_early and writer.can_write_eof():
            writer.write_eof()
        response_bytes = await reader.read()
        writer.close()
        await writer.wait_closed()
        header_part, body_part = response_bytes.split(b"\r\n\r\n", 1)
        status_code = int(header_part.splitlines()[0].split()[1])
        return status_code, json.loads(body_part.decode("utf-8"))

    def test_derive_effort_levels(self) -> None:
        derive = self.srv_mod._derive_effort
        self.assertEqual(derive("gemini-helium-low", None), "low")
        self.assertEqual(derive("gemini-helium-xhigh", None), "xhigh")
        self.assertEqual(derive("gemini-4-argon-high", None), "high")
        self.assertEqual(derive("gemini-4-argon-medium", None), "medium")
        self.assertEqual(derive("gemini-4-argon-max", None), "max")
        self.assertEqual(derive("gemini-helium-low", "HIGH"), "high")
        self.assertEqual(derive("gemini-helium-low", "none"), "none")
        self.assertEqual(derive("custom-model", None), "low")

    async def test_health_endpoint_auth_state_and_version(self) -> None:
        status, body = await self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "agy-api")
        self.assertEqual(body["default_model"], "gemini-helium-low")
        self.assertEqual(body["default_timeout"], 180)
        self.assertTrue(body["default_ephemeral"])
        self.assertFalse(body["authenticated"])
        self.assertEqual(body["github_auth"], "unconfigured")
        self.assertEqual(body["agy_version"], "1.5.25")

        self.state_file.write_text("signed-in", encoding="utf-8")
        self.github_status_file.write_text('{"status": "valid", "login": "octo-ha"}', encoding="utf-8")
        status2, body2 = await self._request("GET", "/health")
        self.assertEqual(status2, 200)
        self.assertTrue(body2["authenticated"])
        self.assertEqual(body2["github_auth"], "valid")

        self.github_status_file.write_text('{"status": "invalid"}', encoding="utf-8")
        status3, body3 = await self._request("GET", "/health")
        self.assertEqual(status3, 200)
        self.assertEqual(body3["github_auth"], "invalid")

    async def test_generate_json_extraction_usage_conversation_and_multimodal_directive(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {
                "prompt": "Describe doorbell clip",
                "files": ["/media/clip1.mp4", "/media/clip2.jpg"],
                "conversation_id": "prev-conv-42",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["model"], "gemini-helium-low")
        self.assertEqual(body["conversation_id"], "conv-test-123")
        self.assertEqual(body["usage"], {"input_tokens": 120, "output_tokens": 45})
        inner = json.loads(body["response"])
        self.assertIn("--model", inner["args"])
        self.assertIn("gemini-helium-low", inner["args"])
        self.assertIn("--effort", inner["args"])
        self.assertIn("low", inner["args"])
        self.assertNotIn("--dangerously-skip-permissions", inner["args"])
        self.assertIn("--output-format", inner["args"])
        self.assertIn("json", inner["args"])
        self.assertIn("--print-timeout", inner["args"])
        self.assertIn("180s", inner["args"])
        self.assertIn("--disable-slash-commands", inner["args"])
        self.assertIn("--add-dir", inner["args"])
        self.assertIn(str(self.media_dir), inner["args"])
        self.assertIn("--conversation", inner["args"])
        self.assertIn("prev-conv-42", inner["args"])
        self.assertIn("- /media/clip1.mp4", inner["prompt"])
        self.assertIn("- /media/clip2.jpg", inner["prompt"])
        self.assertIn("Analyze the attached files/media directly using native multimodal reading", inner["prompt"])
        self.assertIn("Describe doorbell clip", inner["prompt"])

    async def test_structured_json_schema_and_fallback(self) -> None:
        schema = {
            "type": "object",
            "properties": {"person_detected": {"type": "boolean"}},
            "required": ["person_detected"],
        }
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Analyze motion", "json_schema": schema},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["structured"], {"person_detected": True, "count": 2})
        inner = json.loads(body["response"])
        self.assertIn("--json-schema", inner["args"])

        # Fallback when CLI omits structured_output field and encodes JSON in response
        status2, body2 = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_STRUCTURED_FALLBACK", "json_schema": json.dumps(schema)},
        )
        self.assertEqual(status2, 200)
        self.assertEqual(body2["structured"], {"person_detected": True})

        # Invalid schema -> 400
        status3, body3 = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Test", "json_schema": "{bad-json"},
        )
        self.assertEqual(status3, 400)
        self.assertIn("Invalid 'json_schema'", body3["message"])

    async def test_async_mode_returns_202_and_fires_ha_event(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {
                "prompt": "Analyze backyard clip",
                "async": True,
                "event_type": "agy_camera_done",
                "request_id": "req-abc-1",
                "metadata": {"camera": "backyard"},
            },
        )
        self.assertEqual(status, 202)
        self.assertEqual(body["status"], "accepted")
        self.assertTrue(body["async"])
        self.assertEqual(body["event_type"], "agy_camera_done")
        self.assertEqual(body["request_id"], "req-abc-1")

        await asyncio.wait_for(self.event_received.wait(), timeout=5)
        self.assertEqual(len(self.received_events), 1)
        ev_path, ev_auth, ev_body = self.received_events[0]
        self.assertEqual(ev_path, "/api/events/agy_camera_done")
        self.assertEqual(ev_auth, "Bearer test-supervisor-token")
        self.assertEqual(ev_body["status"], "success")
        self.assertEqual(ev_body["request_id"], "req-abc-1")
        self.assertEqual(ev_body["metadata"], {"camera": "backyard"})
        self.assertTrue(ev_body["ephemeral"])
        self.assertNotIn("conversation_id", ev_body)

        # Async with ephemeral=False preserves conversation_id
        self.event_received.clear()
        status_persist, body_persist = await self._request(
            "POST",
            "/api/generate",
            {
                "prompt": "Analyze backyard clip persistent",
                "async": True,
                "ephemeral": False,
                "event_type": "agy_camera_done",
                "request_id": "req-abc-2",
            },
        )
        self.assertEqual(status_persist, 202)
        self.assertFalse(body_persist["ephemeral"])
        await asyncio.wait_for(self.event_received.wait(), timeout=5)
        self.assertEqual(self.received_events[1][2]["conversation_id"], "conv-test-123")
        self.assertNotIn("ephemeral", self.received_events[1][2])

        # Unsafe event_type rejected with 400
        status_bad, body_bad = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Test", "async": True, "event_type": "../services/restart"},
        )
        self.assertEqual(status_bad, 400)
        self.assertIn("Invalid 'event_type'", body_bad["message"])

    async def test_text_only_prompt_omits_multimodal_directive_and_add_dir(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {
                "prompt": "Summarize current energy usage",
                "files": ["", "   "],
            },
        )
        self.assertEqual(status, 200)
        inner = json.loads(body["response"])
        self.assertEqual(inner["prompt"], "Summarize current energy usage")
        self.assertNotIn("Attached media files", inner["prompt"])
        self.assertNotIn("--add-dir", inner["args"])

    async def test_vision_alias_explicit_effort_and_string_file_fallback(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/v1/vision",
            {
                "prompt": "Check snapshot",
                "files": "/media/single.jpg",
                "model": "gemini-4-argon-high",
                "effort": "xhigh",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["model"], "gemini-4-argon-high")
        inner = json.loads(body["response"])
        self.assertIn("xhigh", inner["args"])
        self.assertIn("- /media/single.jpg", inner["prompt"])

    async def test_prefix_banner_noise_before_json_is_stripped(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_PREFIX_NOISE"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["response"], "clean response after banner")
        self.assertEqual(body["usage"], {"tokens": 7})

    async def test_raw_text_fallback_when_cli_not_json(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_RAW_TEXT"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["response"], "raw non-json cli output")
        self.assertNotIn("usage", body)

    async def test_invalid_json_or_non_dict_returns_400(self) -> None:
        status, body = await self._request("POST", "/api/generate", "{not-valid-json")
        self.assertEqual(status, 400)
        self.assertEqual(body["status"], "error")
        self.assertIn("Invalid JSON payload", body["message"])

        status2, body2 = await self._request("POST", "/api/generate", ["a", "list"])
        self.assertEqual(status2, 400)
        self.assertIn("must be an object", body2["message"])

    async def test_invalid_timeout_returns_400(self) -> None:
        for bad_timeout in ("abc", -1, -10, 0, False, True):
            status, body = await self._request("POST", "/api/generate", {"prompt": "Hello", "timeout": bad_timeout})
            self.assertEqual(status, 400, f"Expected 400 for timeout={bad_timeout!r}, got {status}: {body}")
            self.assertEqual(
                body,
                {"status": "error", "message": "Invalid 'timeout': must be a positive integer"},
            )

        # Also check /api/v1/vision rejects falsy 0 and boolean values
        status_alias, body_alias = await self._request("POST", "/api/v1/vision", {"prompt": "Hello", "timeout": 0})
        self.assertEqual(status_alias, 400)
        self.assertIn("Invalid 'timeout'", body_alias["message"])

        # Omitted, None, and "" fall back to DEFAULT_TIMEOUT (180s); positive int 30 is honored
        for payload, expected_arg in (
            ({"prompt": "Hello"}, "180s"),
            ({"prompt": "Hello", "timeout": None}, "180s"),
            ({"prompt": "Hello", "timeout": ""}, "180s"),
            ({"prompt": "Hello", "timeout": 30}, "30s"),
        ):
            status_ok, body_ok = await self._request("POST", "/api/generate", payload)
            self.assertEqual(status_ok, 200, f"Expected 200 for {payload!r}, got {status_ok}: {body_ok}")
            inner = json.loads(body_ok["response"])
            idx = inner["args"].index("--print-timeout")
            self.assertEqual(inner["args"][idx + 1], expected_arg)

    async def test_http_content_length_and_timeout_guards(self) -> None:
        status, body = await self._raw_http(
            b"POST /api/generate HTTP/1.1\r\nHost: localhost\r\nContent-Length: nope\r\n\r\n"
        )
        self.assertEqual(status, 400)
        self.assertIn("Invalid Content-Length", body["message"])

        status, body = await self._raw_http(
            b"POST /api/generate HTTP/1.1\r\nHost: localhost\r\nContent-Length: -5\r\n\r\n"
        )
        self.assertEqual(status, 400)
        self.assertIn("Negative Content-Length", body["message"])

        status, body = await self._raw_http(
            b"POST /api/generate HTTP/1.1\r\nHost: localhost\r\nContent-Length: 99999\r\n\r\n"
        )
        self.assertEqual(status, 413)
        self.assertIn("exceeds maximum allowed size", body["message"])

        status, body = await self._raw_http(
            b'POST /api/generate HTTP/1.1\r\nHost: localhost\r\nContent-Length: 50\r\n\r\n{"prompt":"hi"',
            close_writer_early=True,
        )
        self.assertEqual(status, 400)
        self.assertIn("Incomplete request body", body["message"])

        status, body = await self._raw_http(
            b"POST /api/generate HTTP/1.1\r\nHost: localhost\r\n",
            close_writer_early=False,
        )
        self.assertEqual(status, 408)
        self.assertIn("Timed out reading", body["message"])

    async def test_missing_prompt_returns_400(self) -> None:
        status, body = await self._request("POST", "/api/generate", {"prompt": "   "})
        self.assertEqual(status, 400)
        self.assertEqual(body["status"], "error")
        self.assertIn("Missing 'prompt'", body["message"])

    async def test_unknown_route_returns_404(self) -> None:
        status, body = await self._request("GET", "/api/unknown")
        self.assertEqual(status, 404)
        self.assertEqual(body["status"], "error")
        self.assertIn("/api/unknown", body["message"])

    async def test_timeout_enforcement_returns_504_and_kills_process(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_TIMEOUT", "timeout": 1},
        )
        self.assertEqual(status, 504)
        self.assertEqual(body["status"], "error")
        self.assertIn("timed out after 1 seconds", body["message"])

    async def test_nonzero_exit_code_returns_500(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_FAIL"},
        )
        self.assertEqual(status, 500)
        self.assertEqual(body["status"], "error")
        self.assertIn("simulated agy cli failure", body["message"])

    def _seed_conversation(self, cid: str, create_db: bool = True, create_annotation: bool = True) -> None:
        for sub in ("conversations", "brain", "annotations"):
            (self.cli_data_dir / sub).mkdir(parents=True, exist_ok=True)
        if create_db:
            for suf in (".db", ".db-wal", ".db-shm"):
                (self.cli_data_dir / "conversations" / f"{cid}{suf}").write_text("db", encoding="utf-8")
            (self.cli_data_dir / "brain" / cid).mkdir(parents=True, exist_ok=True)
            (self.cli_data_dir / "brain" / cid / "plan.md").write_text("plan", encoding="utf-8")
        if create_annotation:
            (self.cli_data_dir / "annotations" / f"{cid}.pbtxt").write_text("ann", encoding="utf-8")
        conn = sqlite3.connect(str(self.cli_data_dir / "conversation_summaries.db"))
        conn.execute("CREATE TABLE IF NOT EXISTS conversation_summaries (conversation_id TEXT, title TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS conversations_fts (conversation_id TEXT, body TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS conversation_parents (conversation_id TEXT, parent_id TEXT)")
        conn.execute("INSERT INTO conversation_summaries VALUES (?, ?)", (cid, f"title-{cid}"))
        conn.execute("INSERT INTO conversations_fts VALUES (?, ?)", (cid, f"body-{cid}"))
        conn.execute("INSERT INTO conversation_parents VALUES (?, ?)", (cid, ""))
        conn.commit()
        conn.close()
        pb_entry = _encode_proto_entry(cid, f"sum-{cid}")
        for pb_name in ("jetbox_summaries_proto.pb", "agyhub_summaries_proto.pb"):
            pb_path = self.cli_data_dir / pb_name
            prefix = b"\x10\x2a" if not pb_path.exists() else b""
            with open(pb_path, "ab") as pb_fh:
                pb_fh.write(prefix + pb_entry)

    def _proto_ids(self, pb_name: str) -> list[str]:
        pb_path = self.cli_data_dir / pb_name
        raw = pb_path.read_bytes()
        ids: list[str] = []
        pos = 0
        while pos < len(raw):
            tag, pos = self.srv_mod._read_varint(raw, pos)
            wire_type = tag & 0x07
            if (tag >> 3) == 1 and wire_type == 2:
                length, pos = self.srv_mod._read_varint(raw, pos)
                cid = self.srv_mod._extract_entry_conversation_id(raw[pos : pos + length])
                if cid is not None:
                    ids.append(cid)
                pos += length
            else:
                pos = self.srv_mod._skip_proto_field(raw, pos, wire_type)
        return ids

    def _summary_ids(self, table: str) -> set[str]:
        conn = sqlite3.connect(str(self.cli_data_dir / "conversation_summaries.db"))
        try:
            return {row[0] for row in conn.execute(f"SELECT conversation_id FROM {table}").fetchall()}
        finally:
            conn.close()

    async def test_ephemeral_cleanup_removes_files_and_sqlite_rows_for_sync_and_vision(self) -> None:
        keep_cid = str(uuid.uuid4())
        self._seed_conversation(keep_cid)

        for route in ("/api/generate", "/api/v1/vision"):
            status, body = await self._request(
                "POST",
                route,
                {"prompt": "SIMULATE_EPHEMERAL_ARTIFACTS"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(body["response"], "artifact-ok")
            self.assertTrue(body["ephemeral"])
            self.assertNotIn("conversation_id", body)

        # Only the pre-existing interactive conversation should remain across DBs, annotations, and protobuf caches
        remaining_dbs = sorted(p.name for p in (self.cli_data_dir / "conversations").iterdir())
        self.assertEqual(remaining_dbs, [f"{keep_cid}.db", f"{keep_cid}.db-shm", f"{keep_cid}.db-wal"])
        self.assertEqual([p.name for p in (self.cli_data_dir / "brain").iterdir()], [keep_cid])
        self.assertEqual([p.name for p in (self.cli_data_dir / "annotations").iterdir()], [f"{keep_cid}.pbtxt"])
        for table in ("conversation_summaries", "conversations_fts", "conversation_parents"):
            self.assertEqual(self._summary_ids(table), {keep_cid})
        for pb_name in ("jetbox_summaries_proto.pb", "agyhub_summaries_proto.pb"):
            self.assertEqual(self._proto_ids(pb_name), [keep_cid])
            # Unrelated top-level field 2 (0x10 0x2a) must remain preserved verbatim
            self.assertTrue((self.cli_data_dir / pb_name).read_bytes().startswith(b"\x10\x2a"))
        clean_log = (self.temp_path / "clean_calls.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(clean_log), 2)
        for entry in clean_log:
            self.assertTrue(entry.startswith("conversations clean --yes "))

    async def test_ephemeral_guard_and_validation(self) -> None:
        # 1. Explicit conversation_id is NEVER treated as ephemeral even when ephemeral=True
        resumed_cid = str(uuid.uuid4())
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_EPHEMERAL_ARTIFACTS", "conversation_id": resumed_cid, "ephemeral": True},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["conversation_id"], resumed_cid)
        self.assertNotIn("ephemeral", body)
        self.assertTrue((self.cli_data_dir / "conversations" / f"{resumed_cid}.db").exists())
        self.assertIn(resumed_cid, self._summary_ids("conversation_summaries"))

        # 2. Explicit ephemeral=False persists a new conversation and returns conversation_id
        status2, body2 = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_EPHEMERAL_ARTIFACTS", "ephemeral": "false"},
        )
        self.assertEqual(status2, 200)
        new_cid = body2["conversation_id"]
        self.assertNotIn("ephemeral", body2)
        self.assertTrue((self.cli_data_dir / "conversations" / f"{new_cid}.db").exists())

        # 3. Invalid ephemeral value -> 400
        status3, body3 = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Hello", "ephemeral": "maybe"},
        )
        self.assertEqual(status3, 400)
        self.assertIn("Invalid 'ephemeral'", body3["message"])

        # 4. Non-UUID / path traversal IDs are rejected by cleanup helper
        self.assertFalse(self.srv_mod._cleanup_ephemeral_conversation_sync("../escape", str(self.cli_data_dir)))
        self.assertFalse(self.srv_mod._cleanup_ephemeral_conversation_sync("conv-test-123", str(self.cli_data_dir)))

    async def test_cleanup_orphans_endpoint_prunes_ghost_summaries_and_annotations(self) -> None:
        live_cid = str(uuid.uuid4())
        ghost_cid_1 = str(uuid.uuid4())
        ghost_cid_2 = str(uuid.uuid4())
        self._seed_conversation(live_cid, create_db=True, create_annotation=True)
        self._seed_conversation(ghost_cid_1, create_db=False, create_annotation=True)
        self._seed_conversation(ghost_cid_2, create_db=False, create_annotation=False)

        status, body = await self._request("POST", "/api/cleanup-orphans")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["orphaned_conversations"], 2)
        self.assertEqual(body["removed_rows"], 6)
        self.assertEqual(body["removed_annotations"], 1)
        self.assertEqual(body["removed_proto_entries"], 4)

        self.assertTrue((self.cli_data_dir / "conversations" / f"{live_cid}.db").exists())
        self.assertTrue((self.cli_data_dir / "annotations" / f"{live_cid}.pbtxt").exists())
        self.assertFalse((self.cli_data_dir / "annotations" / f"{ghost_cid_1}.pbtxt").exists())
        for table in ("conversation_summaries", "conversations_fts", "conversation_parents"):
            self.assertEqual(self._summary_ids(table), {live_cid})
        for pb_name in ("jetbox_summaries_proto.pb", "agyhub_summaries_proto.pb"):
            self.assertEqual(self._proto_ids(pb_name), [live_cid])

    def test_cli_prune_orphans_and_corrupt_proto_safety(self) -> None:
        live_cid = str(uuid.uuid4())
        ghost_cid = str(uuid.uuid4())
        self._seed_conversation(live_cid, create_db=True, create_annotation=True)
        self._seed_conversation(ghost_cid, create_db=False, create_annotation=True)

        corrupt_pb = self.cli_data_dir / "agyhub_summaries_proto.pb"
        corrupt_bytes = b"\x0a\x99\x01truncated"
        corrupt_pb.write_bytes(corrupt_bytes)

        env = os.environ.copy()
        env["AGY_CLI_DATA_DIR"] = str(self.cli_data_dir)
        proc = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT), "--prune-orphans"],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=True,
        )
        summary = json.loads(proc.stdout.strip())
        self.assertEqual(summary["orphaned_conversations"], 1)
        self.assertEqual(summary["removed_rows"], 3)
        self.assertEqual(summary["removed_annotations"], 1)
        self.assertEqual(summary["removed_proto_entries"], 1)
        self.assertEqual(self._proto_ids("jetbox_summaries_proto.pb"), [live_cid])
        # Corrupt protobuf file is skipped without error or modification
        self.assertEqual(corrupt_pb.read_bytes(), corrupt_bytes)

    async def test_disable_slash_commands_and_graceful_print_timeout_cleanup(self) -> None:
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Allow skill call", "disable_slash_commands": False},
        )
        self.assertEqual(status, 200)
        inner = json.loads(body["response"])
        self.assertNotIn("--disable-slash-commands", inner["args"])
        self.assertIn("--print-timeout", inner["args"])

        status_bad, body_bad = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "Hello", "disable_slash_commands": "nope"},
        )
        self.assertEqual(status_bad, 400)
        self.assertIn("Invalid 'disable_slash_commands'", body_bad["message"])

        status_to, body_to = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_PRINT_TIMEOUT", "timeout": 15},
        )
        self.assertEqual(status_to, 504)
        self.assertIn("timed out after 15 seconds", body_to["message"])
        conv_dir = self.cli_data_dir / "conversations"
        self.assertEqual(list(conv_dir.iterdir()), [])

    async def test_usage_endpoint_buckets_and_caching(self) -> None:
        status, body = await self._request("GET", "/api/usage")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertFalse(body["cached"])
        self.assertEqual(body["summary"], "call-1")
        self.assertEqual(body["buckets"]["gemini-5h"]["remaining_percent"], 90.1)
        self.assertEqual(body["buckets"]["gemini-weekly"]["remaining_percent"], 82.0)

        # Second call within TTL hits cache without invoking agy again
        status2, body2 = await self._request("GET", "/api/usage")
        self.assertEqual(status2, 200)
        self.assertTrue(body2["cached"])
        self.assertEqual(body2["summary"], "call-1")

        # ?refresh=true bypasses TTL cache
        status3, body3 = await self._request("GET", "/api/usage?refresh=true")
        self.assertEqual(status3, 200)
        self.assertFalse(body3["cached"])
        self.assertEqual(body3["summary"], "call-2")

        # CLI error returns 500 and does not crash server
        (self.temp_path / "fail_usage").write_text("1", encoding="utf-8")
        status_err, body_err = await self._request("GET", "/api/usage?refresh=true")
        self.assertEqual(status_err, 500)
        self.assertIn("not signed in", body_err["message"])

    async def test_compact_conversations_endpoint_and_validation(self) -> None:
        cid = str(uuid.uuid4())
        status, body = await self._request(
            "POST",
            "/api/conversations/compact",
            {"dry_run": True, "delete_backups": True, "conversation_ids": [cid]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["dry_run"])
        self.assertTrue(body["delete_backups"])
        self.assertIn("--yes", body["output"])
        self.assertIn("--dry-run", body["output"])
        self.assertIn("--delete-backups", body["output"])
        self.assertIn(cid, body["output"])

        status_bad, body_bad = await self._request(
            "POST",
            "/api/conversations/compact",
            {"conversation_ids": ["not-a-uuid"]},
        )
        self.assertEqual(status_bad, 400)
        self.assertIn("Invalid 'conversation_ids'", body_bad["message"])

    async def test_unknown_conversation_id_returns_404(self) -> None:
        missing_cid = str(uuid.uuid4())
        status, body = await self._request(
            "POST",
            "/api/generate",
            {"prompt": "SIMULATE_CONV_NOT_FOUND", "conversation_id": missing_cid},
        )
        self.assertEqual(status, 404)
        self.assertEqual(body["status"], "error")
        self.assertIn(missing_cid, body["message"])

    async def test_rejects_flag_injection_in_model_effort_and_conversation_id(self) -> None:
        for bad_payload in (
            {"prompt": "hi", "model": "--dangerously-bad"},
            {"prompt": "hi", "effort": "ultra"},
            {"prompt": "hi", "conversation_id": "--resume-evil"},
        ):
            status, body = await self._request("POST", "/api/generate", bad_payload)
            self.assertEqual(status, 400, f"Expected 400 for {bad_payload}, got {status}: {body}")
            self.assertEqual(body["status"], "error")

    async def test_semaphore_limits_concurrency_to_two(self) -> None:
        results = await asyncio.gather(
            self._request("POST", "/api/generate", {"prompt": "SIMULATE_CONCURRENCY"}),
            self._request("POST", "/api/generate", {"prompt": "SIMULATE_CONCURRENCY"}),
            self._request("POST", "/api/generate", {"prompt": "SIMULATE_CONCURRENCY"}),
            self._request("POST", "/api/generate", {"prompt": "SIMULATE_CONCURRENCY"}),
        )
        for status, body in results:
            self.assertEqual(status, 200)
            active_count = int(body["response"])
            self.assertLessEqual(active_count, 2)

    async def _generate_args(self, payload: dict) -> list[str]:
        status, body = await self._request("POST", "/api/generate", payload)
        self.assertEqual(status, 200, body)
        return json.loads(body["response"])["args"]

    async def _wait_for_file(self, path: Path) -> str:
        for _ in range(100):
            if path.exists() and path.read_text(encoding="utf-8"):
                return path.read_text(encoding="utf-8")
            await asyncio.sleep(0.05)
        self.fail(f"{path} was never written")

    async def _assert_process_gone(self, pid: int) -> None:
        for _ in range(60):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            await asyncio.sleep(0.05)
        self.fail(f"Process {pid} is still running")

    async def test_file_calls_are_read_only_unless_lifted(self) -> None:
        args = await self._generate_args({"prompt": "look", "files": ["/share/snap.jpg"]})
        rules = json.loads(args[args.index("--settings") + 1])["permissions"]
        self.assertEqual(rules["allow"], ["read_file(/share/snap.jpg)"])
        for rule in ("command(*)", "write_file(*)", "mcp(*)", "read_url(*)", "read_file(/proc)", "read_file(/ssl)",
                     "read_file(/data/.config/gh)", "read_file(/data/.gitconfig)",
                     "read_file(/data/.gemini/antigravity-cli/conversations)"):
            self.assertIn(rule, rules["deny"])
        self.assertNotIn("--dangerously-skip-permissions", args)

        lifted = await self._generate_args({"prompt": "look", "files": ["/share/snap.jpg"], "read_only": False})
        self.assertIn("--dangerously-skip-permissions", lifted)
        self.assertNotIn("--settings", lifted)

        text_only = await self._generate_args({"prompt": "look", "read_only": True})
        self.assertIn("--settings", text_only)

        status, _ = await self._request("POST", "/api/generate", {"prompt": "look", "read_only": "maybe"})
        self.assertEqual(status, 400)

    async def test_missing_permission_mode_does_not_skip_permissions(self) -> None:
        del os.environ["AGY_PERMISSION_MODE"]
        self.assertEqual(load_server_module().PERMISSION_MODE, "default")

    async def test_text_calls_follow_permission_mode(self) -> None:
        self.assertIn("--dangerously-skip-permissions", await self._generate_args({"prompt": "hi"}))
        for mode in ("auto", "default", "request_review"):
            self.srv_mod.PERMISSION_MODE = mode
            args = await self._generate_args({"prompt": "hi"})
            self.assertNotIn("--dangerously-skip-permissions", args, mode)
            self.assertNotIn("--settings", args, mode)

    async def test_denied_call_says_which_permission_was_missing(self) -> None:
        self.srv_mod.PERMISSION_MODE = "default"
        status, body = await self._request("POST", "/api/generate", {"prompt": "SIMULATE_DENIED"})
        self.assertEqual((status, body["status"]), (403, "error"))
        self.assertEqual(
            body["message"],
            "agy needed the command permission, but permission_mode 'default' does not grant it to API calls",
        )

        status, body = await self._request("POST", "/api/generate", {"prompt": "SIMULATE_DENIED", "read_only": True})
        self.assertEqual(status, 403)
        self.assertIn("this call is read-only", body["message"])

        status, body = await self._request("POST", "/api/generate", {"prompt": "SIMULATE_DENIED PARTIAL"})
        self.assertEqual((status, body["response"]), (200, "partial answer"))
        self.assertIn("the command permission", body["denied"])

        await self._request("POST", "/api/generate", {"prompt": "SIMULATE_DENIED", "event_type": "denied_done"})
        await asyncio.wait_for(self.event_received.wait(), timeout=5)
        event = self.received_events[-1][2]
        self.assertEqual(event["status"], "error")
        self.assertIn("the command permission", event["message"])

    async def test_denied_call_without_response_field_returns_403(self) -> None:
        denied = 'a tool required the "command" permission that headless mode cannot prompt for, so it was auto-denied'
        for envelope in ({"response": None, "status": "SUCCESS"}, {"status": "SUCCESS", "conversation_id": "c-1"}):
            async def _fake_run(
                *_args: object, envelope: dict = envelope, **_kwargs: object
            ) -> tuple[int, str, str]:
                return 0, json.dumps(envelope), denied

            self.srv_mod._run_agy = _fake_run
            status, body = await self._request("POST", "/api/generate", {"prompt": "hi"})
            self.assertEqual(status, 403, body)

        parse = self.srv_mod._parse_cli_json_output
        self.assertEqual(parse('{"structured_output": {"a": 1}}'), ("", {}, {"structured": {"a": 1}}))
        self.assertEqual(parse('{"person": true}')[0], '{"person": true}')

    async def test_denial_wording_variants(self) -> None:
        for err, expected in (
            ('tools required the "command" and "write_file" permissions that', "the command and write_file permissions"),
            (
                (
                    'a tool required the "command" permission that headless mode cannot prompt for, so it was auto-denied.\n'
                    'a tool required the "mcp" permission that headless mode cannot prompt for, so it was auto-denied.\n'
                    'a tool required the "command" permission that'
                ),
                "the command and mcp permissions",
            ),
            ("the browser tool(s) required approval that headless mode cannot prompt for, so", "a permission"),
        ):
            self.assertIn(f"agy needed {expected}, but", self.srv_mod._explain_denial(f"{err} they were auto-denied", False))
        self.assertIsNone(self.srv_mod._explain_denial("warning: telemetry disabled", False))

    async def test_api_token_protects_everything_but_health(self) -> None:
        self.srv_mod.API_TOKEN = "s3cret"
        self.assertEqual((await self._request("GET", "/health"))[0], 200)
        for method, path in (
            ("GET", "/api/usage"),
            ("POST", "/api/generate"),
            ("POST", "/api/v1/vision"),
            ("POST", "/api/conversations/compact"),
            ("POST", "/api/cleanup-orphans"),
        ):
            payload = {"prompt": "hi"} if method == "POST" else None
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "s3cret"}):
                status, _ = await self._request(method, path, payload, headers)
                self.assertEqual(status, 401, f"{path} {headers}")
        status, _ = await self._request(
            "POST", "/api/generate", {"prompt": "hi"}, {"Authorization": "Bearer s3cret"}
        )
        self.assertEqual(status, 200)

    async def test_async_flag_is_parsed_strictly(self) -> None:
        status, body = await self._request("POST", "/api/generate", {"prompt": "hi", "async": "false"})
        self.assertEqual((status, body["status"]), (200, "success"))
        status, _ = await self._request("POST", "/api/generate", {"prompt": "hi", "async": "true"})
        self.assertEqual(status, 202)
        await asyncio.wait_for(self.event_received.wait(), timeout=5)
        status, _ = await self._request("POST", "/api/generate", {"prompt": "hi", "async": "maybe"})
        self.assertEqual(status, 400)

    async def test_agy_stopping_itself_at_its_time_limit_returns_504(self) -> None:
        # Output recorded from agy 1.6.7, which exits with code 3 when a command outlives the limit
        status, body = await self._request(
            "POST", "/api/generate", {"prompt": "SIMULATE_BACKGROUND_TIMEOUT", "timeout": 15}
        )
        self.assertEqual(status, 504, body)
        self.assertEqual(body["message"], "agy process timed out after 15 seconds")

    async def test_each_timeout_wording_returns_504_but_an_id_does_not(self) -> None:
        stderr = ""

        async def _fake_run(*_args: object, **_kwargs: object) -> tuple[int, str, str]:
            return 3, "", stderr

        self.srv_mod._run_agy = _fake_run
        for stderr in (
            "print timeout after 15s",
            "print-timeout reached",
            '{"reason":"print_timeout"}',
            '{"status":"DEADLINE_EXCEEDED"}',
            "context deadline exceeded",
            "request timed out",
        ):
            with self.subTest(stderr):
                self.assertEqual((await self._request("POST", "/api/generate", {"prompt": "hi"}))[0], 504)

        # The ID comes from the caller, so its text says nothing about what went wrong
        for cid in ("deadline_exceeded", "Print-Timeout"):
            stderr = f'conversation "{cid}" not found'
            with self.subTest(cid):
                status, _ = await self._request("POST", "/api/generate", {"prompt": "hi", "conversation_id": cid})
                self.assertEqual(status, 404)

        # A real timeout still counts, whatever the ID looks like
        for cid, stderr in (
            ("deadline_exceeded", '{"status":"DEADLINE_EXCEEDED"}'),
            ("print_timeout", "resuming conversation print_timeout\nprint timeout after 15s"),
            ("e", "print timeout after 15s"),
        ):
            with self.subTest(cid):
                status, _ = await self._request("POST", "/api/generate", {"prompt": "hi", "conversation_id": cid})
                self.assertEqual(status, 504)

    async def test_timeout_stops_child_processes(self) -> None:
        status, _ = await self._request("POST", "/api/generate", {"prompt": "SIMULATE_CHILD", "timeout": 1})
        self.assertEqual(status, 504)
        await self._assert_process_gone(int(await self._wait_for_file(self.temp_path / "child.pid")))

    async def test_queue_wait_counts_towards_sync_timeout(self) -> None:
        busy = [
            asyncio.create_task(self._request("POST", "/api/generate", {"prompt": "SIMULATE_SLOW", "timeout": 5}))
            for _ in range(2)
        ]
        await self._wait_for_file(self.temp_path / "slow_starts.txt")
        await asyncio.sleep(0.1)
        status, body = await self._request("POST", "/api/generate", {"prompt": "SIMULATE_SLOW late", "timeout": 1})
        self.assertEqual(status, 504)
        self.assertIn("No free inference slot", body["message"])
        self.assertEqual([res[0] for res in await asyncio.gather(*busy)], [200, 200])
        self.assertNotIn("late", (self.temp_path / "slow_starts.txt").read_text(encoding="utf-8"))
        self.assertEqual((await self._request("POST", "/api/generate", {"prompt": "hi"}))[0], 200)

    async def _post_and_hang_up(
        self, prompt: str, hang_up_when: Path | None, *, timeout: int = 30, trailing: bytes = b"", linger: float = 0
    ) -> None:
        body = json.dumps({"prompt": prompt, "timeout": timeout}).encode()
        _, writer = await asyncio.open_connection("127.0.0.1", self.port)
        writer.write(f"POST /api/generate HTTP/1.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body + trailing)
        await writer.drain()
        if hang_up_when is not None:
            await self._wait_for_file(hang_up_when)
        else:
            await asyncio.sleep(0.2)
        await asyncio.sleep(linger)
        writer.close()
        await writer.wait_closed()

    async def test_client_disconnect_stops_running_and_queued_calls(self) -> None:
        pid_file = self.temp_path / "child.pid"
        await self._post_and_hang_up("SIMULATE_CHILD", pid_file)
        await self._assert_process_gone(int(pid_file.read_text(encoding="utf-8")))

        busy = [
            asyncio.create_task(self._request("POST", "/api/generate", {"prompt": "SIMULATE_SLOW", "timeout": 5}))
            for _ in range(2)
        ]
        await self._wait_for_file(self.temp_path / "slow_starts.txt")
        await asyncio.sleep(0.1)
        await self._post_and_hang_up("SIMULATE_SLOW abandoned", None)
        await asyncio.gather(*busy)
        # Both slots must be free again, and the abandoned prompt must never have started
        results = await asyncio.gather(*(self._request("POST", "/api/generate", {"prompt": "hi"}) for _ in range(2)))
        self.assertEqual([res[0] for res in results], [200, 200])
        self.assertNotIn("abandoned", (self.temp_path / "slow_starts.txt").read_text(encoding="utf-8"))

    async def test_disconnect_during_timeout_cleanup_still_kills_the_process(self) -> None:
        self.srv_mod.TERMINATE_GRACE = 1.0
        pid_file = self.temp_path / "child.pid"
        # Times out after 1s, ignores SIGTERM, and the client leaves during the grace period
        await self._post_and_hang_up("SIMULATE_STUBBORN", pid_file, timeout=1, linger=1.3)
        await self._assert_process_gone(int(pid_file.read_text(encoding="utf-8")))

    async def test_disconnect_is_noticed_after_trailing_data(self) -> None:
        pid_file = self.temp_path / "child.pid"
        await self._post_and_hang_up("SIMULATE_CHILD", pid_file, trailing=b"\r\nGET /health HTTP/1.1\r\n")
        await self._assert_process_gone(int(pid_file.read_text(encoding="utf-8")))

    async def test_queue_wait_is_deducted_exactly(self) -> None:
        seen: list[tuple[list[str], float]] = []

        async def _fake_run(cmd: list[str], timeout: float, *_args: object, **_kwargs: object) -> tuple[int, str, str]:
            seen.append((cmd, timeout))
            return 0, '{"response": "ok"}', ""

        self.srv_mod._run_agy = _fake_run
        for _ in range(2):
            await self.srv_mod.SEMAPHORE.acquire()
        queued = asyncio.create_task(self._request("POST", "/api/generate", {"prompt": "hi", "timeout": 1}))
        await asyncio.sleep(0.6)
        self.srv_mod.SEMAPHORE.release()
        self.assertEqual((await queued)[0], 200)
        self.srv_mod.SEMAPHORE.release()
        cmd, limit = seen[0]
        self.assertGreater(limit, 0)
        self.assertLess(limit, 0.6)
        self.assertRegex(cmd[cmd.index("--print-timeout") + 1], r"^0\.[1-6]s$")


if __name__ == "__main__":
    unittest.main()
