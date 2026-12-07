"""Unit and loopback WebSocket protocol tests for `ha_ws.py`."""

from __future__ import annotations

import importlib.util
import io
import json
import socket
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HA_WS_PATH = (
    REPO_ROOT
    / "antigravity"
    / "rootfs"
    / "opt"
    / "antigravity"
    / "defaults"
    / "skills"
    / "home-assistant-core-admin"
    / "scripts"
    / "ha_ws.py"
)


def _load_ha_ws_module():
    spec = importlib.util.spec_from_file_location("ha_ws", HA_WS_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {HA_WS_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ws_mod = _load_ha_ws_module()


class TestHaWs(unittest.TestCase):
    def test_frame_encode_decode_all_payload_lengths(self) -> None:
        for payload in (b"hi", b"A" * 126, b"B" * 300, b"C" * 70000):
            for masked in (False, True):
                raw = ws_mod.encode_frame(payload, opcode=ws_mod.OPCODE_TEXT, masked=masked)
                stream = io.BytesIO(raw)
                fin, opcode, decoded = ws_mod.read_frame(stream.read)
                self.assertTrue(fin)
                self.assertEqual(opcode, ws_mod.OPCODE_TEXT)
                self.assertEqual(decoded, payload)

    def _run_mock_ha_ws_server(
        self,
        *,
        auth_ok: bool = True,
        send_ping: bool = True,
        fragment_response: bool = True,
        cmd_success: bool = True,
    ) -> tuple[socket.socket, list[dict], threading.Thread]:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        seen_msgs: list[dict] = []

        def _serve() -> None:
            conn, _ = srv.accept()
            with conn:
                buf = bytearray()
                while b"\r\n\r\n" not in buf:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf.extend(chunk)
                head_end = buf.index(b"\r\n\r\n")
                head = bytes(buf[:head_end]).decode(errors="replace")
                sec_key = ""
                for line in head.split("\r\n")[1:]:
                    if line.lower().startswith("sec-websocket-key:"):
                        sec_key = line.split(":", 1)[1].strip()
                accept = ws_mod.compute_accept_key(sec_key)
                conn.sendall(
                    (
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode()
                )
                extra = bytearray(buf[head_end + 4 :])

                def _read_exact(n: int) -> bytes:
                    while len(extra) < n:
                        data = conn.recv(4096)
                        if not data:
                            raise EOFError
                        extra.extend(data)
                    out = bytes(extra[:n])
                    del extra[:n]
                    return out

                # 1. Send auth_required
                conn.sendall(ws_mod.encode_frame(b'{"type":"auth_required","ha_version":"2026.12.0"}', masked=False))
                _, _, auth_raw = ws_mod.read_frame(_read_exact)
                seen_msgs.append(json.loads(auth_raw.decode()))

                if not auth_ok:
                    conn.sendall(ws_mod.encode_frame(b'{"type":"auth_invalid","message":"Invalid token"}', masked=False))
                    return

                conn.sendall(ws_mod.encode_frame(b'{"type":"auth_ok"}', masked=False))
                _, _, cmd_raw = ws_mod.read_frame(_read_exact)
                cmd = json.loads(cmd_raw.decode())
                seen_msgs.append(cmd)

                # 2. Send unrelated subscription event before command result
                conn.sendall(ws_mod.encode_frame(b'{"id":99,"type":"event","event":{}}', masked=False))

                # 3. Send Ping and assert client responds with masked Pong
                if send_ping:
                    conn.sendall(ws_mod.encode_frame(b"hb", opcode=ws_mod.OPCODE_PING, masked=False))
                    _, pong_op, pong_payload = ws_mod.read_frame(_read_exact)
                    self.assertEqual(pong_op, ws_mod.OPCODE_PONG)
                    self.assertEqual(pong_payload, b"hb")

                # 4. Send fragmented or single-frame response
                resp_obj = {
                    "id": cmd["id"],
                    "type": "result",
                    "success": cmd_success,
                    "result": [{"area_id": "living_room"}] if cmd_success else None,
                }
                if not cmd_success:
                    resp_obj["error"] = {"code": "not_found", "message": "Unknown item"}
                resp_bytes = json.dumps(resp_obj).encode()
                if fragment_response:
                    mid = len(resp_bytes) // 2
                    conn.sendall(
                        ws_mod.encode_frame(resp_bytes[:mid], opcode=ws_mod.OPCODE_TEXT, masked=False, fin=False)
                    )
                    conn.sendall(
                        ws_mod.encode_frame(resp_bytes[mid:], opcode=ws_mod.OPCODE_CONTINUATION, masked=False, fin=True)
                    )
                else:
                    conn.sendall(ws_mod.encode_frame(resp_bytes, opcode=ws_mod.OPCODE_TEXT, masked=False, fin=True))

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        return srv, seen_msgs, t

    def test_ws_command_handshake_ping_pong_events_and_fragmentation(self) -> None:
        srv, seen, thread = self._run_mock_ha_ws_server(auth_ok=True, send_ping=True, fragment_response=True)
        try:
            port = srv.getsockname()[1]
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = ws_mod.main(
                    [
                        "--url",
                        f"ws://127.0.0.1:{port}/api/websocket",
                        "--token",
                        "ci-ws-token",
                        "config/area_registry/list",
                    ]
                )
            thread.join(timeout=5)
            self.assertEqual(rc, 0, stderr_buf.getvalue())
            parsed = json.loads(stdout_buf.getvalue())
            self.assertTrue(parsed["success"])
            self.assertEqual(parsed["result"][0]["area_id"], "living_room")
            self.assertEqual(seen[0], {"type": "auth", "access_token": "ci-ws-token"})
            self.assertEqual(seen[1]["type"], "config/area_registry/list")
        finally:
            srv.close()

    def test_ws_command_failure_and_auth_invalid_return_nonzero(self) -> None:
        srv, _, thread = self._run_mock_ha_ws_server(
            auth_ok=True, send_ping=False, fragment_response=False, cmd_success=False
        )
        try:
            port = srv.getsockname()[1]
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                rc = ws_mod.main(
                    [
                        "--url",
                        f"ws://127.0.0.1:{port}/api/websocket",
                        "--token",
                        "ci-ws-token",
                        "trace/get",
                        '{"domain":"automation"}',
                    ]
                )
            thread.join(timeout=5)
            self.assertEqual(rc, 1)
            self.assertFalse(json.loads(stdout_buf.getvalue())["success"])
        finally:
            srv.close()

        srv2, _, thread2 = self._run_mock_ha_ws_server(auth_ok=False)
        try:
            port2 = srv2.getsockname()[1]
            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc2 = ws_mod.main(
                    [
                        "--url",
                        f"ws://127.0.0.1:{port2}/api/websocket",
                        "--token",
                        "bad-token",
                        "config/area_registry/list",
                    ]
                )
            thread2.join(timeout=5)
            self.assertEqual(rc2, 1)
            self.assertIn("authentication failed", stderr_buf.getvalue())
        finally:
            srv2.close()


if __name__ == "__main__":
    unittest.main()
