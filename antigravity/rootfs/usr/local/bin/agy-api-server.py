#!/usr/bin/env python3
"""
Antigravity Local REST API Server (agy-api) for Home Assistant.
Supervised by S6-overlay to provide asynchronous local LLM inference over HTTP.
"""

import asyncio
import hmac
import json
import logging
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("agy-api")


def _parse_bool_flag(raw: object, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in ("true", "1", "yes", "on"):
            return True
        if val in ("false", "0", "no", "off"):
            return False
    raise ValueError(f"Invalid boolean value: {raw!r}")


PORT = int(os.environ.get("AGY_API_PORT", "8120"))
DEFAULT_MODEL = os.environ.get("AGY_DEFAULT_MODEL", "gemini-helium-low")
DEFAULT_TIMEOUT = int(os.environ.get("AGY_DEFAULT_TIMEOUT", "120"))
DEFAULT_EPHEMERAL = _parse_bool_flag(os.environ.get("AGY_DEFAULT_EPHEMERAL", "true"), default=True)
WORKSPACE = os.environ.get("AGY_WORKSPACE", "/homeassistant")
MEDIA_DIR = os.environ.get("AGY_MEDIA_DIR", "/media")
STATE_FILE = os.environ.get("AGY_STATE_FILE", "/data/.gemini/antigravity-cli/antigravity_state.pbtxt")
GITHUB_STATUS_FILE = os.environ.get("AGY_GITHUB_STATUS_FILE", "/run/antigravity/github-auth-status.json")
CLI_DATA_DIR = os.environ.get("AGY_CLI_DATA_DIR") or os.path.dirname(STATE_FILE) or "/data/.gemini/antigravity-cli"
HA_API_URL = os.environ.get("AGY_HA_API_URL", "http://supervisor/core/api").rstrip("/")
MAX_BODY_BYTES = int(os.environ.get("AGY_MAX_BODY_BYTES", str(1024 * 1024)))
HTTP_READ_TIMEOUT = float(os.environ.get("AGY_HTTP_READ_TIMEOUT", "10"))
USAGE_CACHE_TTL = float(os.environ.get("AGY_USAGE_CACHE_TTL", "60"))
# Removed from the environment so agy and the commands it runs do not inherit it
API_TOKEN = os.environ.pop("AGY_API_TOKEN", "").strip()
PERMISSION_MODE = os.environ.get("AGY_PERMISSION_MODE", "default").strip().lower()
TERMINATE_GRACE = float(os.environ.get("AGY_TERMINATE_GRACE", "2"))
AGY_BIN = os.environ.get("AGY_BIN") or (
    "/data/bin/agy" if os.path.exists("/data/bin/agy") else (shutil.which("agy") or "/usr/local/bin/agy")
)

# Limit concurrent heavy LLM tasks to avoid starving container resources
SEMAPHORE = asyncio.Semaphore(2)
BACKGROUND_TASKS: set[asyncio.Task] = set()
EVENT_TYPE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
AGY_RESULT_KEYS = frozenset({"response", "status", "conversation_id", "structured_output"})
VALID_EFFORTS = frozenset({"none", "low", "medium", "high", "xhigh", "max"})
SUMMARY_TABLES = ("conversation_summaries", "conversations_fts", "conversation_parents")
PROTO_SUMMARY_FILES = ("jetbox_summaries_proto.pb", "agyhub_summaries_proto.pb")
PROTO_LOCK = threading.Lock()
# agy evaluates Deny > Ask > Allow, so these hold in every permission mode.
READ_ONLY_DENY_RULES = (
    "command(*)",
    "write_file(*)",
    "mcp(*)",
    "read_url(*)",
    "execute_url(*)",
    "read_file(/homeassistant/secrets.yaml)",
    "read_file(/homeassistant/.storage)",
    "read_file(/config/secrets.yaml)",
    "read_file(/config/.storage)",
    "read_file(/data/options.json)",
    "read_file(/data/.gemini/config/mcp_config.json)",
    "read_file(/root/.gemini/config/mcp_config.json)",
    # agy blocks its own login folder as well; only these parts, as it may read others itself
    "read_file(/data/.gemini/antigravity-cli/antigravity_state.pbtxt)",
    "read_file(/root/.gemini/antigravity-cli/antigravity_state.pbtxt)",
    "read_file(/data/.gemini/antigravity-cli/conversations)",
    "read_file(/root/.gemini/antigravity-cli/conversations)",
    "read_file(/data/.config/gh)",
    "read_file(/root/.config/gh)",
    "read_file(/data/.gitconfig)",
    "read_file(/root/.gitconfig)",
    "read_file(/data/.ssh)",
    "read_file(/root/.ssh)",
    "read_file(/proc)",
    "read_file(/run)",
    "read_file(/backup)",
    "read_file(/ssl)",
)
_VERSION_CACHE: tuple[str, float, str] | None = None
_USAGE_CACHE: tuple[float, dict] | None = None


class HttpClientError(Exception):
    """Exception mapped directly to a specific HTTP 4xx response."""

    def __init__(self, status_line: str, message: str) -> None:
        super().__init__(message)
        self.status_line = status_line
        self.message = message


class AgyTimeoutError(TimeoutError):
    """agy ran past its time limit; `stdout` holds whatever it printed before stopping."""

    def __init__(self, message: str, stdout: str = "") -> None:
        super().__init__(message)
        self.stdout = stdout


def _signal_process_group(proc: asyncio.subprocess.Process, sig: signal.Signals) -> None:
    """Signal agy and everything it started (it leads its own process group)."""
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


async def _stop_process(proc: asyncio.subprocess.Process, output: asyncio.Task) -> str:
    """Stop agy's process group, politely first, and return what it had printed."""
    for sig, grace in ((signal.SIGTERM, TERMINATE_GRACE), (signal.SIGKILL, 1.0)):
        _signal_process_group(proc, sig)
        await asyncio.wait({output}, timeout=grace)
        if output.done():
            break
    # Children that outlived agy itself but ignored SIGTERM
    _signal_process_group(proc, signal.SIGKILL)
    if not output.done():
        output.cancel()
        return ""
    if output.cancelled() or output.exception() is not None:
        return ""
    return output.result()[0].decode(errors="replace").strip()


async def _run_agy(
    cmd: list[str],
    timeout: float,
    timeout_message: str,
    on_cancel: Callable[[str], None] | None = None,
) -> tuple[int, str, str]:
    """Run agy in its own process group and return (exit code, stdout, stderr).

    The whole group is stopped on timeout, and also when the caller is cancelled
    because its HTTP client went away.
    """
    env = os.environ.copy()
    env["HOME"] = "/root"
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=WORKSPACE if os.path.isdir(WORKSPACE) else "/root",
        env=env,
        start_new_session=True,
    )
    output = asyncio.create_task(proc.communicate())
    cancelled = False
    try:
        await asyncio.wait({output}, timeout=timeout)
    except asyncio.CancelledError:
        cancelled = True
    if output.done() and not cancelled:
        stdout, stderr = output.result()
        return proc.returncode or 0, stdout.decode(errors="replace").strip(), stderr.decode(errors="replace").strip()

    # Stopping has to run to the end even if the client leaves meanwhile. Otherwise a
    # process that ignores SIGTERM would live on after its inference slot is released.
    stopping = asyncio.create_task(_stop_process(proc, output))
    while not stopping.done():
        try:
            await asyncio.wait({stopping})
        except asyncio.CancelledError:
            cancelled = True
    partial = stopping.result()
    if cancelled:
        if on_cancel is not None:
            await asyncio.to_thread(on_cancel, partial)
        raise asyncio.CancelledError
    raise AgyTimeoutError(timeout_message, partial)


def _build_permission_args(read_only: bool, files: list[str]) -> list[str]:
    """Translate the request's permissions into agy flags.

    Headless agy has nobody to ask, so anything needing approval is denied. Without
    --dangerously-skip-permissions it follows settings.json, which agy-apply-mode
    writes from the app's `permission_mode`.
    """
    if read_only:
        rules = {
            "allow": [f"read_file({path})" for path in files if path.startswith("/")],
            "deny": list(READ_ONLY_DENY_RULES),
        }
        return ["--settings", json.dumps({"permissions": rules}, separators=(",", ":"))]
    if PERMISSION_MODE == "turbo":
        return ["--dangerously-skip-permissions"]
    return []


def _explain_denial(err_text: str, read_only: bool) -> str | None:
    """Describe the tools headless agy refused to run, or return None if it refused none."""
    if "auto-denied" not in err_text:
        return None
    # One line can name several tools, and there can be several lines
    listed = re.findall(r'required the ((?:"[^"]+"[, and]*)+) permission', err_text)
    names = list(dict.fromkeys(name for part in listed for name in re.findall(r'"([^"]+)"', part)))
    needed = f"the {' and '.join(names)} permission{'s' if len(names) > 1 else ''}" if names else "a permission"
    reason = "this call is read-only" if read_only else f"permission_mode '{PERMISSION_MODE}' does not grant it to API calls"
    return f"agy needed {needed}, but {reason}"


def _is_authorized(headers: dict[str, str]) -> bool:
    if not API_TOKEN:
        return True
    scheme, _, credentials = headers.get("authorization", "").partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(credentials.strip().encode(), API_TOKEN.encode())


def _derive_effort(model: str, explicit_effort: str | None) -> str:
    if explicit_effort:
        return str(explicit_effort).strip().lower()
    for suffix in ("none", "low", "medium", "high", "xhigh", "max"):
        if model.endswith(f"-{suffix}"):
            return suffix
    return "low"


def _is_authenticated() -> bool:
    return os.path.exists(STATE_FILE) or bool(os.environ.get("GEMINI_API_KEY"))


async def _check_authenticated() -> bool:
    """Check auth state via `agy login --status` (agy >= 1.6.0), falling back to state file."""
    if os.environ.get("GEMINI_API_KEY"):
        return True
    env = os.environ.copy()
    env["HOME"] = "/root"
    try:
        proc = await asyncio.create_subprocess_exec(
            AGY_BIN,
            "login",
            "--status",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=5)
    except (OSError, TimeoutError):
        return _is_authenticated()
    combined = (stdout_b.decode(errors="replace") + "\n" + stderr_b.decode(errors="replace")).lower()
    if proc.returncode == 0:
        return True
    # Older CLI versions print usage / unknown command instead of exit 1 auth status.
    if proc.returncode == 1 and "usage of" not in combined and "unknown" not in combined:
        return False
    return _is_authenticated()


def _get_github_auth_status() -> str:
    try:
        with open(GITHUB_STATUS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            status = str(data.get("status", "")).strip()
            if status in ("valid", "invalid", "unverified", "unconfigured"):
                return status
    except (OSError, json.JSONDecodeError):
        pass
    return "unconfigured"


async def _get_agy_version() -> str:
    global _VERSION_CACHE
    try:
        mtime = os.path.getmtime(AGY_BIN)
    except OSError:
        return "unknown"

    if _VERSION_CACHE and _VERSION_CACHE[0] == AGY_BIN and _VERSION_CACHE[1] == mtime:
        return _VERSION_CACHE[2]

    try:
        proc = await asyncio.create_subprocess_exec(
            AGY_BIN,
            "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
        version = stdout.decode("utf-8", errors="replace").strip() or "unknown"
    except (OSError, TimeoutError):
        version = "unknown"

    _VERSION_CACHE = (AGY_BIN, mtime, version)
    return version


def _parse_cli_json_output(raw_stdout: str, expect_structured: bool = False) -> tuple[str, dict, dict]:
    """Extract response text, usage dict, and metadata from CLI JSON stdout."""
    candidates = [raw_stdout]
    start_idx = raw_stdout.find("{")
    end_idx = raw_stdout.rfind("}")
    if start_idx != -1 and end_idx > start_idx:
        sliced = raw_stdout[start_idx : end_idx + 1]
        if sliced != raw_stdout:
            candidates.append(sliced)

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                response = parsed.get("response")
                if response is None:
                    # An agy result without an answer; any other JSON is passed through as is
                    response = "" if AGY_RESULT_KEYS & parsed.keys() else raw_stdout
                response_text = str(response).strip()
                usage = parsed.get("usage")
                usage_data = usage if isinstance(usage, dict) else {}
                extra: dict = {}
                if parsed.get("conversation_id"):
                    extra["conversation_id"] = str(parsed["conversation_id"])
                if parsed.get("structured_output") is not None:
                    extra["structured"] = parsed["structured_output"]
                elif expect_structured and response_text:
                    try:
                        extra["structured"] = json.loads(response_text)
                    except json.JSONDecodeError:
                        pass
                return response_text, usage_data, extra
        except json.JSONDecodeError:
            continue

    return raw_stdout.strip(), {}, {}


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    n = len(buf)
    while pos < n:
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("Protobuf varint overflow")
    raise ValueError("Truncated protobuf varint")


def _skip_proto_field(buf: bytes, pos: int, wire_type: int) -> int:
    n = len(buf)
    if wire_type == 0:
        _, pos = _read_varint(buf, pos)
        return pos
    if wire_type == 1:
        if pos + 8 > n:
            raise ValueError("Truncated 64-bit protobuf field")
        return pos + 8
    if wire_type == 2:
        length, pos = _read_varint(buf, pos)
        if pos + length > n:
            raise ValueError("Truncated length-delimited protobuf field")
        return pos + length
    if wire_type == 5:
        if pos + 4 > n:
            raise ValueError("Truncated 32-bit protobuf field")
        return pos + 4
    raise ValueError(f"Unsupported protobuf wire_type: {wire_type}")


def _extract_entry_conversation_id(entry_bytes: bytes) -> str | None:
    """Extract inner field 1 (wire_type=2) UTF-8 conversation_id from a protobuf map entry."""
    pos = 0
    n = len(entry_bytes)
    while pos < n:
        tag, pos = _read_varint(entry_bytes, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 1 and wire_type == 2:
            length, pos = _read_varint(entry_bytes, pos)
            if pos + length > n:
                raise ValueError("Truncated inner conversation_id field")
            return entry_bytes[pos : pos + length].decode("utf-8", errors="strict")
        pos = _skip_proto_field(entry_bytes, pos, wire_type)
    return None


def _filter_proto_summary_file_sync(pb_path: str, should_remove: Callable[[str], bool]) -> int:
    """Atomically filter matching top-level field-1 map entries out of a protobuf summary cache."""
    if not os.path.isfile(pb_path):
        return 0

    with PROTO_LOCK:
        if not os.path.isfile(pb_path):
            return 0
        try:
            st_mode = os.stat(pb_path).st_mode
            with open(pb_path, "rb") as fh:
                raw = fh.read()
        except OSError as err:
            logger.warning("Failed reading protobuf summary cache %s: %s", pb_path, err)
            return 0

        if not raw:
            return 0

        kept_chunks: list[bytes] = []
        removed = 0
        pos = 0
        n = len(raw)
        try:
            while pos < n:
                field_start = pos
                tag, pos = _read_varint(raw, pos)
                field_num = tag >> 3
                wire_type = tag & 0x07
                if field_num == 1 and wire_type == 2:
                    length, payload_start = _read_varint(raw, pos)
                    field_end = payload_start + length
                    if field_end > n:
                        raise ValueError("Truncated top-level protobuf entry")
                    entry_cid = _extract_entry_conversation_id(raw[payload_start:field_end])
                    if entry_cid is not None and should_remove(entry_cid):
                        removed += 1
                    else:
                        kept_chunks.append(raw[field_start:field_end])
                    pos = field_end
                else:
                    field_end = _skip_proto_field(raw, pos, wire_type)
                    kept_chunks.append(raw[field_start:field_end])
                    pos = field_end
        except (ValueError, UnicodeDecodeError) as err:
            logger.warning("Skipping protobuf filter for %s (parse error: %s)", pb_path, err)
            return 0

        if removed == 0:
            return 0

        parent_dir = os.path.dirname(pb_path) or "."
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=parent_dir, prefix=".tmp_pb_", delete=False) as tmp_fh:
                tmp_path = tmp_fh.name
                tmp_fh.write(b"".join(kept_chunks))
                tmp_fh.flush()
                os.fsync(tmp_fh.fileno())
            os.chmod(tmp_path, st_mode)
            os.replace(tmp_path, pb_path)
            tmp_path = None
        except OSError as err:
            logger.warning("Failed writing filtered protobuf summary cache %s: %s", pb_path, err)
            return 0
        finally:
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

        return removed


def _cleanup_ephemeral_conversation_sync(conversation_id: str, cli_data_dir: str = CLI_DATA_DIR) -> bool:
    """Remove all on-disk, SQLite, and protobuf traces of an ephemeral single-shot conversation."""
    if not UUID_RE.match(conversation_id):
        logger.warning("Skipping ephemeral cleanup for non-UUID conversation_id: %r", conversation_id)
        return False

    # Invoke native `agy conversations clean --yes <id>` first (agy >= 1.5.19)
    # so any child subagents created during the turn are also removed cleanly.
    try:
        env = os.environ.copy()
        env["HOME"] = "/root"
        subprocess.run(
            [AGY_BIN, "conversations", "clean", "--yes", conversation_id],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as err:
        logger.debug("Native `agy conversations clean` skipped for %s: %s", conversation_id, err)

    conv_dir = os.path.join(cli_data_dir, "conversations")
    for suffix in (".db", ".db-wal", ".db-shm"):
        path = os.path.join(conv_dir, f"{conversation_id}{suffix}")
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as err:
            logger.warning("Failed to remove ephemeral file %s: %s", path, err)

    brain_dir = os.path.join(cli_data_dir, "brain", conversation_id)
    if os.path.isdir(brain_dir):
        shutil.rmtree(brain_dir, ignore_errors=True)

    annotation_path = os.path.join(cli_data_dir, "annotations", f"{conversation_id}.pbtxt")
    try:
        os.unlink(annotation_path)
    except FileNotFoundError:
        pass
    except OSError as err:
        logger.warning("Failed to remove ephemeral annotation %s: %s", annotation_path, err)

    summaries_db = os.path.join(cli_data_dir, "conversation_summaries.db")
    if os.path.isfile(summaries_db):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(summaries_db, timeout=5.0)
            for table in SUMMARY_TABLES:
                try:
                    conn.execute(f"DELETE FROM {table} WHERE conversation_id = ?", (conversation_id,))
                except sqlite3.OperationalError as err:
                    if "no such table" not in str(err).lower():
                        logger.warning("Failed deleting %s from %s: %s", conversation_id, table, err)
            conn.commit()
        except sqlite3.Error as err:
            logger.warning("SQLite error cleaning ephemeral conversation %s: %s", conversation_id, err)
        finally:
            if conn is not None:
                conn.close()

    for pb_name in PROTO_SUMMARY_FILES:
        _filter_proto_summary_file_sync(
            os.path.join(cli_data_dir, pb_name),
            lambda cid: cid == conversation_id,
        )

    return True


def _prune_orphaned_summaries_sync(cli_data_dir: str = CLI_DATA_DIR) -> dict:
    """Remove ghost summary rows, annotations, and protobuf cache entries missing conversations/<id>.db."""
    conv_dir = os.path.join(cli_data_dir, "conversations")
    if not os.path.isdir(conv_dir):
        return {
            "orphaned_conversations": 0,
            "removed_rows": 0,
            "removed_annotations": 0,
            "removed_proto_entries": 0,
        }

    existing_ids: set[str] = set()
    try:
        for entry in os.scandir(conv_dir):
            if entry.is_file() and entry.name.endswith(".db"):
                cid = entry.name[:-3]
                if UUID_RE.match(cid):
                    existing_ids.add(cid)
    except OSError as err:
        logger.warning("Failed scanning conversations directory %s: %s", conv_dir, err)
        return {
            "orphaned_conversations": 0,
            "removed_rows": 0,
            "removed_annotations": 0,
            "removed_proto_entries": 0,
        }

    removed_annotations = 0
    ann_dir = os.path.join(cli_data_dir, "annotations")
    if os.path.isdir(ann_dir):
        try:
            for entry in os.scandir(ann_dir):
                if entry.is_file() and entry.name.endswith(".pbtxt"):
                    cid = entry.name[:-6]
                    if UUID_RE.match(cid) and cid not in existing_ids:
                        try:
                            os.unlink(entry.path)
                            removed_annotations += 1
                        except OSError as err:
                            logger.warning("Failed removing orphan annotation %s: %s", entry.path, err)
        except OSError as err:
            logger.warning("Failed scanning annotations directory %s: %s", ann_dir, err)

    orphan_ids: set[str] = set()
    removed_rows = 0
    summaries_db = os.path.join(cli_data_dir, "conversation_summaries.db")
    if os.path.isfile(summaries_db):
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(summaries_db, timeout=5.0)
            present_tables: list[str] = []
            for table in SUMMARY_TABLES:
                try:
                    rows = conn.execute(f"SELECT DISTINCT conversation_id FROM {table}").fetchall()
                    present_tables.append(table)
                    for (cid,) in rows:
                        if isinstance(cid, str) and UUID_RE.match(cid) and cid not in existing_ids:
                            orphan_ids.add(cid)
                except sqlite3.OperationalError as err:
                    if "no such table" not in str(err).lower():
                        logger.warning("Failed scanning %s for orphans: %s", table, err)

            if orphan_ids and present_tables:
                orphan_list = sorted(orphan_ids)
                chunk_size = 400
                for start in range(0, len(orphan_list), chunk_size):
                    chunk = orphan_list[start : start + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    for table in present_tables:
                        cur = conn.execute(
                            f"DELETE FROM {table} WHERE conversation_id IN ({placeholders})",
                            chunk,
                        )
                        if cur.rowcount and cur.rowcount > 0:
                            removed_rows += cur.rowcount
                conn.commit()
        except sqlite3.Error as err:
            logger.warning("SQLite error pruning orphaned summaries: %s", err)
        finally:
            if conn is not None:
                conn.close()

    removed_proto_entries = 0
    for pb_name in PROTO_SUMMARY_FILES:
        removed_proto_entries += _filter_proto_summary_file_sync(
            os.path.join(cli_data_dir, pb_name),
            lambda cid: bool(UUID_RE.match(cid)) and cid not in existing_ids,
        )

    return {
        "orphaned_conversations": len(orphan_ids),
        "removed_rows": removed_rows,
        "removed_annotations": removed_annotations,
        "removed_proto_entries": removed_proto_entries,
    }


def _extract_json_dict(raw_stdout: str) -> dict | None:
    candidates = [raw_stdout]
    start_idx = raw_stdout.find("{")
    end_idx = raw_stdout.rfind("}")
    if start_idx != -1 and end_idx > start_idx:
        sliced = raw_stdout[start_idx : end_idx + 1]
        if sliced != raw_stdout:
            candidates.append(sliced)
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


async def _fetch_agy_usage(force_refresh: bool = False) -> dict:
    """Fetch account quota via `agy usage --json` (agy >= 1.5.22) with short TTL caching."""
    global _USAGE_CACHE
    now = time.time()
    if not force_refresh and _USAGE_CACHE and (now - _USAGE_CACHE[0]) < USAGE_CACHE_TTL:
        return {**_USAGE_CACHE[1], "cached": True}

    returncode, raw_stdout, err_text = await _run_agy(
        [AGY_BIN, "usage", "--json"],
        15.0,
        "agy usage timed out after 15 seconds",
    )
    if returncode != 0:
        raise RuntimeError(f"agy usage exited with code {returncode}: {err_text or raw_stdout}")

    parsed = _extract_json_dict(raw_stdout)
    if parsed is None:
        raise RuntimeError(f"Unexpected non-JSON output from `agy usage --json`: {raw_stdout[:200]}")

    cmd_data = (parsed.get("command") or {}).get("data") or {}
    groups = cmd_data.get("groups") if isinstance(cmd_data.get("groups"), list) else []
    buckets: dict[str, dict] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        group_name = str(group.get("name", ""))
        for bucket in group.get("buckets") or []:
            if not isinstance(bucket, dict):
                continue
            bucket_id = str(bucket.get("id", "")).strip()
            if not bucket_id:
                continue
            frac = bucket.get("remaining_fraction")
            pct = round(float(frac) * 100.0, 1) if isinstance(frac, int | float) else None
            entry: dict = {
                "group": group_name,
                "name": str(bucket.get("name", "")),
                "window": str(bucket.get("window", "")),
                "remaining_fraction": frac,
                "remaining_percent": pct,
                "reset_time": str(bucket.get("reset_time", "")),
            }
            if bucket.get("description"):
                entry["description"] = str(bucket["description"])
            buckets[bucket_id] = entry

    result = {
        "status": "ok",
        "cached": False,
        "fetched_at": int(now),
        "summary": str(parsed.get("response", "")).strip(),
        "groups": groups,
        "buckets": buckets,
    }
    _USAGE_CACHE = (now, result)
    return result


async def _compact_conversations(
    dry_run: bool = False,
    delete_backups: bool = False,
    conversation_ids: list[str] | None = None,
) -> dict:
    """Run `agy conversations compact --yes` (agy >= 1.5.20) to shrink idle saved conversations."""
    cmd = [AGY_BIN, "conversations", "compact", "--yes"]
    if dry_run:
        cmd.append("--dry-run")
    if delete_backups:
        cmd.append("--delete-backups")
    if conversation_ids:
        cmd.extend(conversation_ids)

    async with SEMAPHORE:
        returncode, raw_stdout, err_text = await _run_agy(
            cmd,
            120.0,
            "agy conversations compact timed out after 120 seconds",
        )
    if returncode != 0:
        raise RuntimeError(f"agy conversations compact exited with code {returncode}: {err_text or raw_stdout}")

    return {
        "status": "ok",
        "dry_run": dry_run,
        "delete_backups": delete_backups,
        "output": raw_stdout,
    }


async def run_agy_inference(
    prompt: str,
    files: list[str],
    model: str,
    effort: str,
    timeout: int,
    json_schema: str | None = None,
    conversation_id: str | None = None,
    ephemeral: bool = False,
    disable_slash_commands: bool = True,
    read_only: bool = False,
    queue_counts: bool = True,
) -> dict:
    """Run one prompt through agy.

    With `queue_counts`, waiting for a free slot uses up `timeout`, because a
    synchronous caller is waiting too. Async jobs get their full time once started.
    """
    start_time = time.monotonic()
    effective_ephemeral = bool(ephemeral) and not bool(conversation_id)

    clean_files = [str(f).strip() for f in files if str(f).strip()]
    if clean_files:
        file_list = "\n".join(f"- {f}" for f in clean_files)
        full_prompt = (
            f"Attached files for analysis:\n{file_list}\n\n"
            f"Directive: Analyze the attached files/media directly using native multimodal reading. "
            f"Do not invoke terminal tools, ffmpeg, or background processes unless explicitly requested.\n\n"
            f"Instructions:\n{prompt}"
        )
    else:
        full_prompt = prompt

    def _build_cmd(run_timeout: float) -> list[str]:
        cmd = [AGY_BIN, "--model", model, "--effort", effort]
        cmd.extend(_build_permission_args(read_only, clean_files))
        cmd.extend(["--output-format", "json", "--print-timeout", f"{max(0.1, round(run_timeout, 1)):g}s"])
        if disable_slash_commands:
            cmd.append("--disable-slash-commands")
        if clean_files and MEDIA_DIR and os.path.isdir(MEDIA_DIR):
            cmd.extend(["--add-dir", MEDIA_DIR])
        if json_schema:
            cmd.extend(["--json-schema", json_schema])
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        cmd.extend(["-p", full_prompt])
        return cmd

    def _cleanup_partial(partial_stdout: str) -> None:
        """Remove the ephemeral conversation of a run that did not finish."""
        if not effective_ephemeral or not partial_stdout:
            return
        _, _, partial_extra = _parse_cli_json_output(partial_stdout)
        if partial_extra.get("conversation_id"):
            _cleanup_ephemeral_conversation_sync(partial_extra["conversation_id"])

    no_slot_message = f"No free inference slot within {timeout} seconds"
    try:
        await asyncio.wait_for(SEMAPHORE.acquire(), timeout=timeout if queue_counts else None)
    except TimeoutError as err:
        raise TimeoutError(no_slot_message) from err
    try:
        run_timeout = timeout - (time.monotonic() - start_time) if queue_counts else float(timeout)
        if run_timeout <= 0:
            raise TimeoutError(no_slot_message)
        returncode, raw_stdout, err_text = await _run_agy(
            _build_cmd(run_timeout),
            # agy stops itself at --print-timeout; long runs get a grace period to do so cleanly
            run_timeout + 5 if run_timeout >= 10 else run_timeout,
            f"agy process timed out after {timeout} seconds",
            on_cancel=_cleanup_partial,
        )
    except AgyTimeoutError as err:
        await asyncio.to_thread(_cleanup_partial, err.stdout)
        raise
    finally:
        SEMAPHORE.release()

    elapsed = round(time.monotonic() - start_time, 2)

    if returncode != 0:
        await asyncio.to_thread(_cleanup_partial, raw_stdout)
        combined_err = f"{err_text}\n{raw_stdout}".lower()
        # A "conversation ... not found" line quotes the caller's ID, which could contain such a phrase
        diagnostics = "\n".join(
            line
            for line in combined_err.splitlines()
            if not ("not found" in line and ("conversation" in line or "trajectory" in line))
        )
        # agy spells these with spaces, hyphens or underscores depending on version and message
        normalized_err = re.sub(r"[-_]", " ", diagnostics)
        if any(tok in normalized_err for tok in ("timed out", "deadline exceeded", "print timeout")):
            raise TimeoutError(f"agy process timed out after {timeout} seconds")
        if conversation_id and (
            ("conversation" in combined_err and "not found" in combined_err)
            or ("trajectory" in combined_err and "not found" in combined_err)
        ):
            raise HttpClientError("404 Not Found", f"Conversation '{conversation_id}' not found")
        raise RuntimeError(f"agy exited with code {returncode}: {err_text or raw_stdout}")

    # agy still exits 0 when it had to deny a tool
    denial = _explain_denial(err_text, read_only)
    if denial:
        logger.warning("agy denied tools that needed approval (read_only=%s): %s", read_only, err_text[:500])

    response_text, usage_data, extra = _parse_cli_json_output(raw_stdout, expect_structured=bool(json_schema))

    if effective_ephemeral:
        created_cid = extra.pop("conversation_id", None)
        if created_cid:
            await asyncio.to_thread(_cleanup_ephemeral_conversation_sync, created_cid)

    if denial and not response_text and extra.get("structured") is None:
        raise HttpClientError("403 Forbidden", denial)

    result: dict = {
        "status": "success",
        "response": response_text,
        "model": model,
        "duration_seconds": elapsed,
    }
    result.update(extra)
    if denial:
        result["denied"] = denial
    if effective_ephemeral:
        result["ephemeral"] = True
    if usage_data:
        result["usage"] = usage_data

    return result


def _post_ha_event_sync(event_type: str, payload: dict) -> None:
    token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
    if not token:
        logger.warning("Skipping HA event '%s' callback: SUPERVISOR_TOKEN is not set", event_type)
        return

    url = f"{HA_API_URL}/events/{event_type}"
    data = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except (urllib.error.URLError, OSError):
        logger.exception("Failed to fire Home Assistant event '%s'", event_type)


async def _run_async_and_emit(
    event_type: str,
    request_id: str,
    prompt: str,
    files: list[str],
    model: str,
    effort: str,
    timeout: int,
    json_schema: str | None,
    conversation_id: str | None,
    metadata: dict | None,
    ephemeral: bool = False,
    disable_slash_commands: bool = True,
    read_only: bool = False,
) -> None:
    try:
        result = await run_agy_inference(
            prompt,
            files,
            model,
            effort,
            timeout,
            json_schema=json_schema,
            conversation_id=conversation_id,
            ephemeral=ephemeral,
            disable_slash_commands=disable_slash_commands,
            read_only=read_only,
            queue_counts=False,
        )
        event_payload = {**result, "request_id": request_id}
    except (HttpClientError, RuntimeError, TimeoutError, OSError, ValueError) as err:
        logger.exception("Async inference '%s' failed", request_id)
        event_payload = {
            "status": "error",
            "request_id": request_id,
            "model": model,
            "message": str(err),
        }

    if metadata:
        event_payload["metadata"] = metadata

    await asyncio.to_thread(_post_ha_event_sync, event_type, event_payload)


async def _send_json(writer: asyncio.StreamWriter, status_line: str, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode()
    header = (
        f"HTTP/1.1 {status_line}\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode()
    writer.write(header + body)
    await writer.drain()


async def _read_http_request(reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str], bytes] | None:
    try:
        line = await asyncio.wait_for(reader.readline(), timeout=HTTP_READ_TIMEOUT)
    except TimeoutError as err:
        raise HttpClientError("408 Request Timeout", "Timed out reading HTTP request line") from err

    if not line:
        return None

    parts = line.decode("utf-8", errors="replace").strip().split()
    if len(parts) < 2:
        return None
    method, raw_path = parts[0].upper(), parts[1]

    headers: dict[str, str] = {}
    while True:
        try:
            header_line = await asyncio.wait_for(reader.readline(), timeout=HTTP_READ_TIMEOUT)
        except TimeoutError as err:
            raise HttpClientError("408 Request Timeout", "Timed out reading HTTP headers") from err
        if header_line in (b"\r\n", b"\n", b""):
            break
        decoded = header_line.decode("utf-8", errors="replace")
        if ":" in decoded:
            key, val = decoded.split(":", 1)
            headers[key.strip().lower()] = val.strip()

    raw_length = headers.get("content-length", "0").strip()
    try:
        content_length = int(raw_length)
    except ValueError as err:
        raise HttpClientError("400 Bad Request", f"Invalid Content-Length header: {raw_length!r}") from err

    if content_length < 0:
        raise HttpClientError("400 Bad Request", "Negative Content-Length is not allowed")
    if content_length > MAX_BODY_BYTES:
        raise HttpClientError(
            "413 Payload Too Large",
            f"Request body exceeds maximum allowed size of {MAX_BODY_BYTES} bytes",
        )

    if content_length == 0:
        return method, raw_path, headers, b"{}"

    try:
        body = await asyncio.wait_for(reader.readexactly(content_length), timeout=HTTP_READ_TIMEOUT)
    except TimeoutError as err:
        raise HttpClientError("408 Request Timeout", "Timed out reading request body") from err
    except asyncio.IncompleteReadError as err:
        raise HttpClientError("400 Bad Request", "Incomplete request body received") from err

    return method, raw_path, headers, body


async def _wait_for_disconnect(reader: asyncio.StreamReader) -> None:
    """Return once the client hangs up, ignoring anything it sends before that."""
    try:
        while await reader.read(4096):
            pass
    except OSError:
        pass


async def _run_while_connected(reader: asyncio.StreamReader, inference: asyncio.Task) -> dict | None:
    """Await `inference`, cancelling it if the client disconnects first (returns None)."""
    watcher = asyncio.create_task(_wait_for_disconnect(reader))
    try:
        await asyncio.wait({inference, watcher}, return_when=asyncio.FIRST_COMPLETED)
        return inference.result() if inference.done() else None
    finally:
        watcher.cancel()
        inference.cancel()
        await asyncio.gather(watcher, inference, return_exceptions=True)


class AgyApiServer:
    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            parsed_req = await _read_http_request(reader)
            if parsed_req is None:
                return
            method, raw_path, headers, body = parsed_req
            path, _, query_str = raw_path.partition("?")
            query_params = urllib.parse.parse_qs(query_str)

            # Route: Healthcheck
            if path == "/health" and method == "GET":
                agy_version = await _get_agy_version()
                await _send_json(
                    writer,
                    "200 OK",
                    {
                        "status": "ok",
                        "service": "agy-api",
                        "default_model": DEFAULT_MODEL,
                        "default_timeout": DEFAULT_TIMEOUT,
                        "default_ephemeral": DEFAULT_EPHEMERAL,
                        "authenticated": await _check_authenticated(),
                        "github_auth": _get_github_auth_status(),
                        "agy_version": agy_version,
                    },
                )
                return

            # Every other route can run agy, so it needs the token when one is configured
            if not _is_authorized(headers):
                raise HttpClientError("401 Unauthorized", "Missing or invalid API token")

            # Route: Account quota usage (`agy usage --json`)
            if path == "/api/usage" and method == "GET":
                refresh_vals = query_params.get("refresh") or []
                force_refresh = any(v.strip().lower() in ("true", "1", "yes") for v in refresh_vals)
                usage_info = await _fetch_agy_usage(force_refresh=force_refresh)
                await _send_json(writer, "200 OK", usage_info)
                return

            # Route: Compact idle saved conversations (`agy conversations compact`)
            if path == "/api/conversations/compact" and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8", errors="replace"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    await _send_json(writer, "400 Bad Request", {"status": "error", "message": "Invalid JSON payload"})
                    return
                if not isinstance(data, dict):
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "JSON payload must be an object"},
                    )
                    return
                try:
                    dry_run = _parse_bool_flag(data.get("dry_run"), default=False)
                    delete_backups = _parse_bool_flag(data.get("delete_backups"), default=False)
                except ValueError as err:
                    await _send_json(writer, "400 Bad Request", {"status": "error", "message": str(err)})
                    return
                raw_ids = data.get("conversation_ids")
                conv_ids: list[str] | None = None
                if raw_ids is not None:
                    if not isinstance(raw_ids, list) or not all(
                        isinstance(cid, str) and UUID_RE.match(cid.strip()) for cid in raw_ids
                    ):
                        await _send_json(
                            writer,
                            "400 Bad Request",
                            {"status": "error", "message": "Invalid 'conversation_ids': must be a list of UUIDs"},
                        )
                        return
                    conv_ids = [cid.strip() for cid in raw_ids]
                compact_result = await _compact_conversations(
                    dry_run=dry_run,
                    delete_backups=delete_backups,
                    conversation_ids=conv_ids,
                )
                await _send_json(writer, "200 OK", compact_result)
                return

            # Route: Prune orphaned ghost summaries & annotations
            if path == "/api/cleanup-orphans" and method == "POST":
                summary = await asyncio.to_thread(_prune_orphaned_summaries_sync)
                await _send_json(writer, "200 OK", {"status": "ok", **summary})
                return

            # Route: /api/generate
            if path in ("/api/generate", "/api/v1/vision") and method == "POST":
                try:
                    data = json.loads(body.decode("utf-8", errors="replace"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    await _send_json(writer, "400 Bad Request", {"status": "error", "message": "Invalid JSON payload"})
                    return

                if not isinstance(data, dict):
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "JSON payload must be an object"},
                    )
                    return

                prompt = str(data.get("prompt", "")).strip()
                raw_files = data.get("files", [])
                files = [raw_files] if isinstance(raw_files, str) else (raw_files if isinstance(raw_files, list) else [])

                model = str(data.get("model") or DEFAULT_MODEL).strip()
                if not MODEL_ID_RE.match(model):
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'model': must start with alphanumeric (._- allowed)"},
                    )
                    return
                effort = _derive_effort(model, data.get("effort"))
                if effort not in VALID_EFFORTS:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {
                            "status": "error",
                            "message": "Invalid 'effort': must be one of none, low, medium, high, xhigh, max",
                        },
                    )
                    return

                raw_schema = data.get("json_schema")
                json_schema: str | None = None
                if raw_schema is not None:
                    if isinstance(raw_schema, dict):
                        json_schema = json.dumps(raw_schema, separators=(",", ":"))
                    elif isinstance(raw_schema, str) and raw_schema.strip():
                        try:
                            json.loads(raw_schema)
                        except json.JSONDecodeError:
                            await _send_json(
                                writer,
                                "400 Bad Request",
                                {"status": "error", "message": "Invalid 'json_schema': must be valid JSON"},
                            )
                            return
                        json_schema = raw_schema.strip()
                    else:
                        await _send_json(
                            writer,
                            "400 Bad Request",
                            {"status": "error", "message": "Invalid 'json_schema': must be an object or JSON string"},
                        )
                        return

                raw_conv = data.get("conversation_id")
                conversation_id = str(raw_conv).strip() if raw_conv else None
                if conversation_id is not None and not CONVERSATION_ID_RE.match(conversation_id):
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {
                            "status": "error",
                            "message": "Invalid 'conversation_id': must start with alphanumeric (._- allowed)",
                        },
                    )
                    return

                try:
                    requested_ephemeral = _parse_bool_flag(data.get("ephemeral"), default=DEFAULT_EPHEMERAL)
                except ValueError:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'ephemeral': must be a boolean"},
                    )
                    return
                # Safety guard: never clean up an explicitly resumed conversation
                ephemeral = False if conversation_id else requested_ephemeral

                try:
                    disable_slash_commands = _parse_bool_flag(data.get("disable_slash_commands"), default=True)
                except ValueError:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'disable_slash_commands': must be a boolean"},
                    )
                    return

                # Files such as camera images can carry text aimed at the agent, so
                # analysing them must not be able to change anything by default.
                try:
                    read_only = _parse_bool_flag(data.get("read_only"), default=bool(files))
                except ValueError:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'read_only': must be a boolean"},
                    )
                    return

                raw_timeout = data.get("timeout")
                try:
                    if raw_timeout is None or raw_timeout == "":
                        timeout = DEFAULT_TIMEOUT
                    elif isinstance(raw_timeout, bool):
                        raise ValueError("timeout cannot be a boolean")
                    else:
                        timeout = int(raw_timeout)
                    if timeout <= 0:
                        raise ValueError("timeout must be positive")
                except (ValueError, TypeError):
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'timeout': must be a positive integer"},
                    )
                    return

                if not prompt:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Missing 'prompt'"},
                    )
                    return

                try:
                    is_async = _parse_bool_flag(data.get("async"), default=False) or bool(data.get("event_type"))
                except ValueError:
                    await _send_json(
                        writer,
                        "400 Bad Request",
                        {"status": "error", "message": "Invalid 'async': must be a boolean"},
                    )
                    return
                if is_async:
                    event_type = str(data.get("event_type") or "agy_generate_complete").strip()
                    if not EVENT_TYPE_RE.match(event_type):
                        await _send_json(
                            writer,
                            "400 Bad Request",
                            {"status": "error", "message": "Invalid 'event_type': alphanumeric/._- only"},
                        )
                        return
                    raw_meta = data.get("metadata")
                    if raw_meta is not None and not isinstance(raw_meta, dict):
                        await _send_json(
                            writer,
                            "400 Bad Request",
                            {"status": "error", "message": "Invalid 'metadata': must be a JSON object"},
                        )
                        return
                    request_id = str(data.get("request_id") or uuid.uuid4().hex)
                    task = asyncio.create_task(
                        _run_async_and_emit(
                            event_type=event_type,
                            request_id=request_id,
                            prompt=prompt,
                            files=files,
                            model=model,
                            effort=effort,
                            timeout=timeout,
                            json_schema=json_schema,
                            conversation_id=conversation_id,
                            metadata=raw_meta,
                            ephemeral=ephemeral,
                            disable_slash_commands=disable_slash_commands,
                            read_only=read_only,
                        )
                    )
                    BACKGROUND_TASKS.add(task)
                    task.add_done_callback(BACKGROUND_TASKS.discard)
                    await _send_json(
                        writer,
                        "202 Accepted",
                        {
                            "status": "accepted",
                            "async": True,
                            "event_type": event_type,
                            "request_id": request_id,
                            "model": model,
                            "ephemeral": ephemeral,
                        },
                    )
                    return

                logger.info(
                    "Running inference (model=%s, effort=%s, files=%d, timeout=%ds, structured=%s, ephemeral=%s, read_only=%s)...",
                    model,
                    effort,
                    len(files),
                    timeout,
                    bool(json_schema),
                    ephemeral,
                    read_only,
                )
                inference = asyncio.create_task(
                    run_agy_inference(
                        prompt,
                        files,
                        model,
                        effort,
                        timeout,
                        json_schema=json_schema,
                        conversation_id=conversation_id,
                        ephemeral=ephemeral,
                        disable_slash_commands=disable_slash_commands,
                        read_only=read_only,
                    )
                )
                result = await _run_while_connected(reader, inference)
                if result is None:
                    logger.info("Client disconnected; inference stopped (model=%s)", model)
                    return
                logger.info(
                    "Inference completed in %.2fs (model=%s)",
                    result["duration_seconds"],
                    model,
                )
                await _send_json(writer, "200 OK", result)
                return

            await _send_json(
                writer,
                "404 Not Found",
                {"status": "error", "message": f"Path '{path}' not found"},
            )
        except HttpClientError as err:
            logger.warning("Client error (%s): %s", err.status_line, err.message)
            await _send_json(
                writer,
                err.status_line,
                {"status": "error", "message": err.message},
            )
        except TimeoutError as err:
            logger.error("Request timed out: %s", err)
            await _send_json(
                writer,
                "504 Gateway Timeout",
                {"status": "error", "message": str(err)},
            )
        except Exception as err:
            logger.exception("Unhandled error handling request")
            await _send_json(
                writer,
                "500 Internal Server Error",
                {"status": "error", "message": str(err)},
            )
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                logger.debug("Socket close failed cleanly", exc_info=True)


async def main() -> None:
    try:
        prune_stats = await asyncio.to_thread(_prune_orphaned_summaries_sync)
        if (
            prune_stats["orphaned_conversations"]
            or prune_stats["removed_annotations"]
            or prune_stats["removed_proto_entries"]
        ):
            logger.info(
                "Pruned %d orphaned summaries (%d rows), %d annotations, and %d protobuf entries on startup.",
                prune_stats["orphaned_conversations"],
                prune_stats["removed_rows"],
                prune_stats["removed_annotations"],
                prune_stats["removed_proto_entries"],
            )
    except Exception:
        logger.warning("Startup orphan summary pruning failed cleanly", exc_info=True)

    server_handler = AgyApiServer()
    server = await asyncio.start_server(
        server_handler.handle_client,
        "0.0.0.0",
        PORT,
    )
    logger.info(
        "Antigravity API bridge listening on port %d (model: %s, timeout: %ds, ephemeral: %s, "
        "permission mode: %s, token: %s)...",
        PORT,
        DEFAULT_MODEL,
        DEFAULT_TIMEOUT,
        DEFAULT_EPHEMERAL,
        PERMISSION_MODE,
        "required" if API_TOKEN else "not set",
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    if "--prune-orphans" in sys.argv[1:]:
        print(json.dumps(_prune_orphaned_summaries_sync()))
        sys.exit(0)
    asyncio.run(main())
