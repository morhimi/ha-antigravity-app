#!/usr/bin/env python3
"""Zero-dependency RFC 6455 WebSocket client for Home Assistant Core API.

Connects to `ws://supervisor/core/websocket` (or `--url` / `HA_WS_URL`),
authenticates with `$SUPERVISOR_TOKEN` (or `--token`), sends a single JSON
command, skips asynchronous event frames, and prints the matching JSON result.

Usage examples:
  ha_ws.py '{"type": "config/area_registry/list"}'
  ha_ws.py config/entity_registry/list
  ha_ws.py trace/list '{"domain": "automation"}'
  printf '%s' '{"type":"lovelace/config"}' | ha_ws.py --stdin
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import socket
import ssl
import struct
import sys
import urllib.parse
from collections.abc import Callable

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_WS_URL = "ws://supervisor/core/websocket"

OPCODE_CONTINUATION = 0x0
OPCODE_TEXT = 0x1
OPCODE_BINARY = 0x2
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
OPCODE_PONG = 0xA


def compute_accept_key(sec_key: str) -> str:
    """Compute the RFC 6455 Sec-WebSocket-Accept header value."""
    digest = hashlib.sha1((sec_key.strip() + WS_MAGIC_GUID).encode()).digest()
    return base64.b64encode(digest).decode()


def encode_frame(
    payload: bytes,
    opcode: int = OPCODE_TEXT,
    *,
    masked: bool = True,
    mask_key: bytes | None = None,
    fin: bool = True,
) -> bytes:
    """Encode a single RFC 6455 WebSocket frame supporting 7-bit, 16-bit, and 64-bit lengths."""
    first_byte = (0x80 if fin else 0x00) | (opcode & 0x0F)
    length = len(payload)
    mask_bit = 0x80 if masked else 0x00

    header = bytearray([first_byte])
    if length < 126:
        header.append(mask_bit | length)
    elif length <= 0xFFFF:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if masked:
        key = mask_key if mask_key is not None else secrets.token_bytes(4)
        if len(key) != 4:
            raise ValueError("WebSocket mask key must be exactly 4 bytes")
        header.extend(key)
        masked_payload = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
        return bytes(header) + masked_payload

    return bytes(header) + payload


def read_frame(read_exact: Callable[[int], bytes]) -> tuple[bool, int, bytes]:
    """Decode one RFC 6455 WebSocket frame using a fixed-byte reader callback."""
    first, second = struct.unpack("!BB", read_exact(2))
    fin = bool(first & 0x80)
    opcode = first & 0x0F
    is_masked = bool(second & 0x80)
    length = second & 0x7F

    if length == 126:
        (length,) = struct.unpack("!H", read_exact(2))
    elif length == 127:
        (length,) = struct.unpack("!Q", read_exact(8))

    mask_key = read_exact(4) if is_masked else b""
    payload = read_exact(length) if length > 0 else b""
    if is_masked:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

    return fin, opcode, payload


class WSClient:
    """Minimal synchronous RFC 6455 client tailored for Home Assistant Core WebSocket."""

    def __init__(self, url: str = DEFAULT_WS_URL, timeout: float = 15.0) -> None:
        self.url = url
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._buffer = bytearray()

    def _read_exact(self, nbytes: int) -> bytes:
        assert self._sock is not None
        while len(self._buffer) < nbytes:
            chunk = self._sock.recv(max(4096, nbytes - len(self._buffer)))
            if not chunk:
                raise ConnectionError("WebSocket connection closed unexpectedly")
            self._buffer.extend(chunk)
        out = bytes(self._buffer[:nbytes])
        del self._buffer[:nbytes]
        return out

    def connect(self) -> None:
        parsed = urllib.parse.urlparse(self.url)
        if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
            raise ValueError(f"Unsupported WebSocket URL: {self.url!r}")

        port = parsed.port or (443 if parsed.scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        raw_sock = socket.create_connection((parsed.hostname, port), timeout=self.timeout)
        if parsed.scheme == "wss":
            ctx = ssl.create_default_context()
            self._sock = ctx.wrap_socket(raw_sock, server_hostname=parsed.hostname)
        else:
            self._sock = raw_sock

        sec_key = base64.b64encode(secrets.token_bytes(16)).decode()
        host_header = parsed.netloc
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {sec_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode())

        # Read HTTP Upgrade headers up to \r\n\r\n while retaining any extra frame bytes in _buffer
        raw_head = bytearray()
        while b"\r\n\r\n" not in raw_head:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("Server closed connection during WebSocket handshake")
            raw_head.extend(chunk)
            if len(raw_head) > 65536:
                raise ConnectionError("WebSocket handshake response headers too large")

        head_end = raw_head.index(b"\r\n\r\n")
        header_bytes = bytes(raw_head[:head_end])
        leftover = bytes(raw_head[head_end + 4 :])
        if leftover:
            self._buffer.extend(leftover)

        lines = header_bytes.decode(errors="replace").split("\r\n")
        status_line = lines[0] if lines else ""
        if " 101 " not in status_line:
            raise ConnectionError(f"WebSocket handshake failed: {status_line}")

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        expected_accept = compute_accept_key(sec_key)
        actual_accept = headers.get("sec-websocket-accept", "")
        if actual_accept != expected_accept:
            raise ConnectionError("WebSocket handshake Sec-WebSocket-Accept mismatch")

    def send_json(self, data: dict) -> None:
        assert self._sock is not None
        payload = json.dumps(data, ensure_ascii=False).encode()
        self._sock.sendall(encode_frame(payload, opcode=OPCODE_TEXT, masked=True))

    def recv_json(self) -> dict:
        assert self._sock is not None
        fragments: list[bytes] = []
        expecting_continuation = False

        while True:
            fin, opcode, payload = read_frame(self._read_exact)
            if opcode == OPCODE_PING:
                self._sock.sendall(encode_frame(payload, opcode=OPCODE_PONG, masked=True))
                continue
            if opcode == OPCODE_PONG:
                continue
            if opcode == OPCODE_CLOSE:
                raise ConnectionError("Server closed WebSocket connection")

            if opcode in (OPCODE_TEXT, OPCODE_BINARY):
                if expecting_continuation:
                    raise ConnectionError("Received new data frame before previous fragmented message finished")
                fragments = [payload]
                if fin:
                    return json.loads(b"".join(fragments).decode(errors="replace"))
                expecting_continuation = True
                continue

            if opcode == OPCODE_CONTINUATION:
                if not expecting_continuation:
                    raise ConnectionError("Unexpected WebSocket continuation frame")
                fragments.append(payload)
                if fin:
                    return json.loads(b"".join(fragments).decode(errors="replace"))
                continue

            raise ConnectionError(f"Unsupported WebSocket opcode: {opcode}")

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.sendall(encode_frame(b"", opcode=OPCODE_CLOSE, masked=True))
            except OSError:
                pass
            try:
                self._sock.close()
            finally:
                self._sock = None


def call_ws_command(
    command: dict,
    *,
    url: str = DEFAULT_WS_URL,
    token: str,
    timeout: float = 15.0,
) -> dict:
    """Connect to Home Assistant Core WebSocket, authenticate, run one command, and return response."""
    client = WSClient(url=url, timeout=timeout)
    try:
        client.connect()
        greeting = client.recv_json()
        if greeting.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected initial WebSocket message: {greeting}")

        client.send_json({"type": "auth", "access_token": token})
        auth_resp = client.recv_json()
        if auth_resp.get("type") != "auth_ok":
            msg = auth_resp.get("message") or auth_resp.get("type") or "authentication failed"
            raise PermissionError(f"Home Assistant WebSocket authentication failed: {msg}")

        msg_payload = dict(command)
        cmd_id = int(msg_payload.get("id") or 1)
        msg_payload["id"] = cmd_id
        client.send_json(msg_payload)

        while True:
            resp = client.recv_json()
            if resp.get("id") == cmd_id:
                return resp
    finally:
        client.close()


def _parse_command_args(args: argparse.Namespace) -> dict:
    if args.stdin:
        raw = sys.stdin.read().strip()
        if not raw:
            raise ValueError("Expected JSON command on stdin")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or "type" not in parsed:
            raise ValueError("Stdin JSON command must be an object containing 'type'")
        return parsed

    if not args.target:
        raise ValueError("Provide a JSON command, a command type, or --stdin")

    first = args.target.strip()
    if first.startswith("{"):
        parsed = json.loads(first)
        if not isinstance(parsed, dict) or "type" not in parsed:
            raise ValueError("JSON command must be an object containing 'type'")
        return parsed

    command: dict = {"type": first}
    if args.params:
        extra = json.loads(args.params)
        if not isinstance(extra, dict):
            raise ValueError("Optional second argument must be a JSON object")
        command.update(extra)
        command.setdefault("type", first)
    return command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute a single Home Assistant Core WebSocket API command."
    )
    parser.add_argument(
        "target",
        nargs="?",
        help="Full JSON command object or WebSocket command type (e.g. config/area_registry/list).",
    )
    parser.add_argument(
        "params",
        nargs="?",
        help="Optional JSON object of additional parameters when 'target' is a command type.",
    )
    parser.add_argument("--stdin", action="store_true", help="Read full JSON command from stdin.")
    parser.add_argument(
        "--url",
        default=os.environ.get("HA_WS_URL") or DEFAULT_WS_URL,
        help=f"Home Assistant WebSocket URL (default: {DEFAULT_WS_URL}).",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("SUPERVISOR_TOKEN") or "",
        help="Access token (defaults to $SUPERVISOR_TOKEN).",
    )
    parser.add_argument("--timeout", type=float, default=15.0, help="Socket timeout in seconds.")
    args = parser.parse_args(argv)

    try:
        command = _parse_command_args(args)
    except (ValueError, json.JSONDecodeError) as err:
        sys.stderr.write(f"Invalid command input: {err}\n")
        return 1

    token = args.token.strip()
    if not token:
        sys.stderr.write("Missing authentication token ($SUPERVISOR_TOKEN or --token).\n")
        return 1

    try:
        resp = call_ws_command(command, url=args.url, token=token, timeout=args.timeout)
    except Exception as err:  # noqa: BLE001
        sys.stderr.write(f"WebSocket request failed: {err}\n")
        return 1

    sys.stdout.write(json.dumps(resp, indent=2, ensure_ascii=False) + "\n")
    return 0 if resp.get("success") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
