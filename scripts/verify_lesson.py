#!/usr/bin/env python3
"""Shared lesson artifact verifier for HTML lessons.

Usage:
    python3 scripts/verify_lesson.py <artifact-path> [options]

The runner validates the artifact file, local resource dependencies (HTML and
linked CSS), and JavaScript syntax, then loads the page through a configurable
headless Chrome/Chromium browser (CDP), evaluates DOM/text/JS assertions,
captures console/page errors, optionally writes screenshot and rendered DOM
outputs, and emits a schema_version 1 test-evidence object compatible with
``study.py artifact --test-evidence-file`` and ``verify-session``.

The result is always structured JSON on stdout; diagnostics and browser logs
never contaminate stdout. Use ``--evidence-out`` to write the same JSON to a
file and ``--attach-target`` to attach it to an artifact in a session.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import copy
import json
import os
import queue
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from study_lib.common import iso, now_utc  # noqa: E402
from study_lib.mutation import verify_commit_postconditions  # noqa: E402

VERIFY_LESSON_SCHEMA_VERSION = 1
DEFAULT_TIMEOUT_SECONDS = 20.0
JS_SCRIPT_TYPES = {
    "", "text/javascript", "application/javascript", "application/x-javascript",
    "module", "text/ecmascript", "application/ecmascript",
}
RESOURCE_ATTRS = {
    "img": ("src",),
    "source": ("src",),
    "audio": ("src",),
    "video": ("src", "poster"),
    "iframe": ("src",),
    "embed": ("src",),
    "object": ("data",),
    "input": ("src",),
}
IGNORED_SCHEMES = {
    "http", "https", "data", "mailto", "tel", "javascript", "blob", "about", "ws", "wss",
}
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.I)
CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?['\"]([^'\"]+)['\"]", re.I)


class VerificationError(Exception):
    """Verification failure with a user-facing message."""


class BrowserError(VerificationError):
    """Browser launch, protocol, or runtime failure."""


class BrowserTimeoutError(BrowserError):
    """Browser operation exceeded the configured timeout."""


# ---------------------------------------------------------------------------
# Static HTML / dependency / JavaScript validation
# ---------------------------------------------------------------------------

class _ArtifactParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.dependencies: list[dict] = []
        self.scripts: list[dict] = []
        self._current_script: dict | None = None

    def _attrs(self, attrs) -> dict:
        return {str(key).lower(): (value if value is not None else "") for key, value in attrs}

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        values = self._attrs(attrs)
        if tag == "script":
            src = values.get("src")
            script_type = (values.get("type") or "").split(";", 1)[0].strip().lower()
            if src:
                self.dependencies.append({
                    "tag": tag, "attr": "src", "url": src, "type": script_type,
                })
                if script_type in JS_SCRIPT_TYPES:
                    self.scripts.append({
                        "kind": "external", "src": src, "attrs": values,
                        "label": f"script[{src}]", "type": script_type,
                    })
            elif script_type in JS_SCRIPT_TYPES:
                self._current_script = {
                    "kind": "inline", "attrs": values,
                    "label": f"inline script #{sum(1 for item in self.scripts if item['kind'] == 'inline') + 1}",
                    "type": script_type, "parts": [],
                }
            return
        if tag == "link":
            href = values.get("href")
            rel = (values.get("rel") or "").strip().lower()
            if href and (
                not rel
                or any(token in rel.split() for token in ("stylesheet", "icon", "preload", "modulepreload", "prefetch"))
            ):
                self.dependencies.append({
                    "tag": tag, "attr": "href", "url": href, "rel": rel,
                    "type": "css" if "stylesheet" in rel.split() else "",
                })
            return
        for attr in RESOURCE_ATTRS.get(tag, ()):
            value = values.get(attr)
            if value:
                self.dependencies.append({"tag": tag, "attr": attr, "url": value})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() == "script":
            self._finish_script()

    def handle_data(self, data):
        if self._current_script is not None:
            self._current_script["parts"].append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script":
            self._finish_script()

    def _finish_script(self):
        if self._current_script is None:
            return
        script = self._current_script
        script["content"] = "".join(script.pop("parts"))
        self.scripts.append(script)
        self._current_script = None

    def close(self):
        super().close()
        self._finish_script()


def _is_remote_url(url: str) -> bool:
    cleaned = (url or "").strip()
    if not cleaned:
        return True
    if cleaned.startswith("//"):
        return True
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() in IGNORED_SCHEMES:
        return True
    return False


def _resolve_local_reference(base_dir: Path, url: str) -> Path:
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme == "file":
        raw_path = urllib.request.url2pathname(urllib.parse.unquote(parsed.path))
        if parsed.netloc and parsed.netloc not in {"localhost"}:
            raw_path = f"//{parsed.netloc}{raw_path}"
        return Path(raw_path)
    raw_path = urllib.parse.unquote(parsed.path)
    if not raw_path:
        raw_path = ""
    path = Path(raw_path)
    if path.is_absolute():
        return path
    return (base_dir / path).resolve()


def _validate_local_dependencies(artifact: Path, parser: _ArtifactParser) -> dict:
    errors: list[str] = []
    checked: list[str] = []
    seen: set[Path] = set()
    css_queue: list[tuple[Path, str]] = []

    def check_dependency(base_dir: Path, url: str, label: str, *, kind: str = "") -> Path | None:
        if _is_remote_url(url):
            return None
        resolved = _resolve_local_reference(base_dir, url)
        if not resolved.is_file():
            errors.append(f"{label}: missing local dependency {url!r} (resolved {resolved})")
            return None
        if not any(resolved == item for item in checked_paths):
            checked_paths.append(resolved)
            checked.append(f"{label}: {url} -> {resolved.name}")
        if kind == "css" or resolved.suffix.lower() == ".css":
            if resolved not in seen:
                seen.add(resolved)
                css_queue.append((resolved, label))
        return resolved

    checked_paths: list[Path] = []
    for dep in parser.dependencies:
        kind = dep.get("type", "")
        check_dependency(artifact.parent, dep["url"], f"<{dep['tag']}>", kind=kind)

    while css_queue:
        css_path, source_label = css_queue.pop(0)
        try:
            css_text = css_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            errors.append(f"CSS dependency {css_path} could not be read: {error}")
            continue
        references: list[str] = []
        references.extend(match.group(2).strip() for match in CSS_URL_RE.finditer(css_text))
        references.extend(match.group(1).strip() for match in CSS_IMPORT_RE.finditer(css_text))
        for reference in references:
            if reference and not reference.startswith("#"):
                check_dependency(css_path.parent, reference, f"{css_path.name} ({source_label})")

    return {
        "passed": not errors,
        "details": errors,
        "checked_count": len(checked),
        "checked": checked,
    }


def _basic_js_syntax_errors(source: str, label: str) -> list[str]:
    """Conservative fallback checker used only when Node is unavailable."""

    errors: list[str] = []
    stack: list[tuple[str, int]] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    index = 0
    line = 1
    length = len(source)
    while index < length:
        char = source[index]
        next_char = source[index + 1] if index + 1 < length else ""
        if char == "\n":
            line += 1
            index += 1
            continue
        if char in ("'", '"', "`"):
            quote = char
            start_line = line
            index += 1
            closed = False
            while index < length:
                current = source[index]
                if current == "\\":
                    index += 2
                    continue
                if current == "\n":
                    line += 1
                    if quote != "`":
                        errors.append(f"{label}: unterminated string starting at line {start_line}")
                        return errors
                if current == quote:
                    index += 1
                    closed = True
                    break
                index += 1
            if not closed:
                errors.append(f"{label}: unterminated string starting at line {start_line}")
                return errors
            continue
        if char == "/" and next_char == "/":
            while index < length and source[index] != "\n":
                index += 1
            continue
        if char == "/" and next_char == "*":
            start_line = line
            end = source.find("*/", index + 2)
            if end == -1:
                errors.append(f"{label}: unterminated block comment starting at line {start_line}")
                return errors
            line += source[index:end + 2].count("\n")
            index = end + 2
            continue
        if char in "([{":
            stack.append((char, line))
            index += 1
            continue
        if char in ")]}":
            if not stack or stack[-1][0] != pairs[char]:
                errors.append(f"{label}: unexpected closing {char!r} at line {line}")
                return errors
            stack.pop()
            index += 1
            continue
        index += 1
    if stack:
        opener, start_line = stack[-1]
        errors.append(f"{label}: unclosed {opener!r} starting at line {start_line}")
    return errors


def _collect_js_sources(artifact: Path, parser: _ArtifactParser) -> list[dict]:
    items: list[dict] = []
    for script in parser.scripts:
        if script["kind"] == "inline":
            content = script.get("content", "")
            if content.strip():
                items.append({
                    "label": script["label"],
                    "source": content,
                    "module": script.get("type") == "module",
                })
        else:
            src = script["src"]
            if _is_remote_url(src):
                continue
            resolved = _resolve_local_reference(artifact.parent, src)
            if not resolved.is_file():
                continue  # dependency check already reported the missing file
            try:
                content = resolved.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as error:
                items.append({
                    "label": script["label"],
                    "source": "",
                    "module": script.get("type") == "module",
                    "read_error": str(error),
                })
                continue
            if content.strip():
                items.append({
                    "label": script["label"],
                    "source": content,
                    "module": script.get("type") == "module",
                    "path": str(resolved),
                })
    return items


def _find_node(explicit: str | None = None) -> str | None:
    candidate = explicit or os.environ.get("VERIFY_LESSON_NODE")
    if candidate:
        found = shutil.which(candidate)
        if found:
            return found
        if Path(candidate).is_file():
            return str(Path(candidate))
        return None
    for name in ("node", "nodejs"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _validate_js_syntax(items: list[dict], *, node_path: str | None = None,
                        timeout: float = 10.0) -> dict:
    errors: list[str] = []
    for item in items:
        if item.get("read_error"):
            errors.append(f"{item['label']}: could not read script: {item['read_error']}")
    readable = [item for item in items if not item.get("read_error")]
    node = _find_node(node_path)
    checker = "node --check" if node else "builtin-conservative"
    if not readable:
        return {"passed": not errors, "details": errors, "checker": checker, "checked_count": 0}
    if node:
        with tempfile.TemporaryDirectory(prefix="verify-lesson-js-") as temporary:
            directory = Path(temporary)
            for index, item in enumerate(readable, 1):
                suffix = ".mjs" if item.get("module") else ".js"
                script_path = directory / f"script-{index}{suffix}"
                script_path.write_text(item["source"], encoding="utf-8")
                try:
                    completed = subprocess.run(
                        [node, "--check", str(script_path)],
                        capture_output=True, text=True, timeout=timeout,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    errors.append(f"{item['label']}: JavaScript syntax check timed out")
                    continue
                except OSError as error:
                    node = None
                    break
                if completed.returncode != 0:
                    message = (completed.stderr or completed.stdout or "").strip()
                    lines = [line.strip() for line in message.splitlines() if line.strip()]
                    detail_line = next(
                        (line for line in lines if "SyntaxError" in line or "Error" in line),
                        lines[-1] if lines else "syntax error",
                    )
                    errors.append(f"{item['label']}: JavaScript syntax error: {detail_line}")
        if node is None:
            checker = "builtin-conservative"
    if node is None:
        for item in readable:
            errors.extend(_basic_js_syntax_errors(item["source"], item["label"]))
    return {
        "passed": not errors,
        "details": errors,
        "checker": checker,
        "checked_count": len(readable),
    }


# ---------------------------------------------------------------------------
# Minimal CDP WebSocket client and headless Chrome runner
# ---------------------------------------------------------------------------

class _CDPWebSocket:
    def __init__(self, url: str, timeout: float):
        if not url.startswith("ws://"):
            raise BrowserError(f"unsupported browser websocket URL: {url}")
        rest = url[5:]
        host_port, _, path = rest.partition("/")
        host, _, port_text = host_port.partition(":")
        if not port_text:
            raise BrowserError(f"browser websocket URL is missing a port: {url}")
        self.sock = socket.create_connection((host, int(port_text)), timeout=timeout)
        self.buffer = b""
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.sock.sendall(request)
        header = b""
        while b"\r\n\r\n" not in header:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("browser websocket handshake failed")
            header += chunk
            if len(header) > 65536:
                raise BrowserError("browser websocket handshake header too large")
        head, _, remainder = header.partition(b"\r\n\r\n")
        self.buffer = remainder
        first_line = head.split(b"\r\n", 1)[0]
        if b" 101 " not in first_line and not first_line.endswith(b" 101"):
            raise BrowserError(f"browser websocket handshake rejected: {first_line.decode(errors='replace')}")
        self.closed = False

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        try:
            self.sock.sendall(bytes(header) + masked)
        except OSError as error:
            raise BrowserError(f"browser websocket send failed: {error}") from error

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def _take(self, count: int, deadline: float) -> bytes:
        while len(self.buffer) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BrowserTimeoutError("browser websocket read timed out")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(max(65536, count - len(self.buffer)))
            except socket.timeout as error:
                raise BrowserTimeoutError("browser websocket read timed out") from error
            except OSError as error:
                raise BrowserError(f"browser websocket read failed: {error}") from error
            if not chunk:
                raise BrowserError("browser websocket closed unexpectedly")
            self.buffer += chunk
        data = self.buffer[:count]
        self.buffer = self.buffer[count:]
        return data

    def _read_message(self, deadline: float) -> str:
        fragments: list[bytes] = []
        fragment_opcode = None
        while True:
            first, second = self._take(2, deadline)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._take(2, deadline))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._take(8, deadline))[0]
            mask_key = self._take(4, deadline) if masked else b""
            payload = self._take(length, deadline) if length else b""
            if masked and mask_key:
                payload = bytes(value ^ mask_key[index % 4] for index, value in enumerate(payload))
            if opcode == 0x9:  # ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                self.closed = True
                raise BrowserError("browser websocket closed")
            if opcode in (0x1, 0x2):
                fragments = [payload]
                fragment_opcode = opcode
                if not fin:
                    continue
            elif opcode == 0x0 and fragments:
                fragments.append(payload)
                if not fin:
                    continue
            else:
                continue
            data = b"".join(fragments)
            return data.decode("utf-8", errors="replace")

    def recv_text(self, deadline: float) -> str:
        return self._read_message(deadline)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


class _ChromeSession:
    def __init__(self, browser: str, timeout: float):
        self.browser = browser
        self.timeout = float(timeout)
        self.deadline = time.monotonic() + self.timeout
        self.profile_dir = tempfile.mkdtemp(prefix="verify-lesson-chrome-")
        self.process: subprocess.Popen | None = None
        self.websocket: _CDPWebSocket | None = None
        self.stderr_lines: list[str] = []
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.loaded_events: set[str] = set()
        self._message_id = 0
        self._stderr_queue: queue.Queue = queue.Queue()
        self._stderr_thread: threading.Thread | None = None

    def _start(self) -> None:
        command = [
            self.browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--disable-features=Translate,MediaRouter",
            "--remote-debugging-port=0",
            f"--user-data-dir={self.profile_dir}",
            "--window-size=1440,1000",
            "about:blank",
        ]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            command.insert(1, "--no-sandbox")
        try:
            self.process = subprocess.Popen(
                command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, bufsize=1,
            )
        except OSError as error:
            raise BrowserError(f"could not launch browser {self.browser!r}: {error}") from error

        def drain_stderr():
            try:
                assert self.process.stderr is not None
                for line in self.process.stderr:
                    self.stderr_lines.append(line.rstrip("\n"))
                    self._stderr_queue.put(line)
            except Exception:
                pass

        self._stderr_thread = threading.Thread(target=drain_stderr, daemon=True)
        self._stderr_thread.start()
        ws_url = None
        while time.monotonic() < self.deadline:
            remaining = self.deadline - time.monotonic()
            if self.process.poll() is not None and self._stderr_queue.empty():
                break
            try:
                line = self._stderr_queue.get(timeout=max(0.01, min(remaining, 0.25)))
            except queue.Empty:
                continue
            if "DevTools listening on " in line:
                ws_url = line.split("DevTools listening on ", 1)[1].strip()
                break
        if not ws_url:
            self.process.poll()
            tail = "\n".join(self.stderr_lines[-8:])
            if self.process.returncode is not None:
                raise BrowserError(
                    f"browser exited before DevTools was ready (exit {self.process.returncode}): {tail}"
                )
            raise BrowserTimeoutError(f"timed out waiting for browser DevTools endpoint: {tail}")

        parsed = urllib.parse.urlsplit(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port
        if port is None:
            raise BrowserError(f"invalid browser DevTools URL: {ws_url}")
        target_ws = None
        try:
            with urllib.request.urlopen(
                f"http://{host}:{port}/json/list", timeout=max(0.5, self.deadline - time.monotonic()),
            ) as response:
                targets = json.loads(response.read().decode("utf-8"))
        except Exception as error:
            raise BrowserError(f"could not list browser targets: {error}") from error
        for target in targets:
            if isinstance(target, dict) and target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                target_ws = target["webSocketDebuggerUrl"]
                break
        if not target_ws:
            raise BrowserError("browser did not expose a page target")
        self.websocket = _CDPWebSocket(target_ws, timeout=max(0.5, self.deadline - time.monotonic()))

    def _handle_event(self, message: dict) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            description = (details.get("exception") or {}).get("description")
            text = details.get("text") or "JavaScript exception"
            location = ""
            if isinstance(details.get("lineNumber"), int):
                location = f" (line {details.get('lineNumber') + 1})"
            detail = description or text
            self.page_errors.append(f"{detail}{location}")
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") in {"error", "assert"}:
                pieces = []
                for arg in params.get("args") or []:
                    if isinstance(arg, dict):
                        if "value" in arg:
                            pieces.append(str(arg["value"]))
                        elif arg.get("description"):
                            pieces.append(str(arg["description"]))
                self.console_errors.append(" ".join(pieces) or f"console.{params.get('type')}")
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            if entry.get("level") == "error":
                text = entry.get("text") or "log error"
                url = entry.get("url")
                self.console_errors.append(f"{text} ({url})" if url else str(text))
        elif method in {"Page.loadEventFired", "Page.domContentEventFired"}:
            self.loaded_events.add(method)

    def call(self, method: str, params: dict | None = None) -> dict:
        if self.websocket is None:
            raise BrowserError("browser websocket is not connected")
        self._message_id += 1
        message_id = self._message_id
        self.websocket.send_text(json.dumps({
            "id": message_id, "method": method, "params": params or {},
        }))
        while True:
            raw = self.websocket.recv_text(self.deadline)
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if message.get("id") == message_id:
                if "error" in message:
                    raise BrowserError(f"{method} failed: {message['error']}")
                return message.get("result") or {}
            if "method" in message:
                self._handle_event(message)

    def drain_pending_events(self) -> None:
        """Read and process any queued protocol events without blocking long."""

        if self.websocket is None:
            return
        self.websocket.sock.settimeout(0.01)
        try:
            while True:
                raw = self.websocket.recv_text(time.monotonic() + 0.01)
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if "method" in message:
                    self._handle_event(message)
        except (socket.timeout, BrowserTimeoutError):
            pass
        except BrowserError:
            pass

    def evaluate(self, expression: str) -> dict:
        response = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if response.get("exceptionDetails"):
            details = response["exceptionDetails"]
            description = (details.get("exception") or {}).get("description")
            return {"value": None, "exception": description or details.get("text") or "evaluation exception"}
        result = response.get("result") or {}
        if "value" in result:
            value = result["value"]
        else:
            value = result.get("subtype") not in {"null"} and result.get("type") != "undefined"
        return {"value": value, "exception": None}

    def probe(self, request: dict) -> dict:
        try:
            self._start()
            try:
                self.call("Emulation.setDeviceMetricsOverride", {
                    "width": 1440, "height": 1000, "deviceScaleFactor": 1, "mobile": False,
                })
            except BrowserError:
                pass
            self.call("Page.enable")
            self.call("Runtime.enable")
            self.call("Log.enable")
            self.loaded_events.clear()
            self.call("Page.navigate", {"url": request["file_url"]})
            while "Page.loadEventFired" not in self.loaded_events:
                if time.monotonic() >= self.deadline:
                    raise BrowserTimeoutError(
                        f"timed out waiting for page load after {self.timeout:g}s"
                    )
                if self.websocket is None:
                    raise BrowserError("browser websocket closed")
                try:
                    raw = self.websocket.recv_text(self.deadline)
                except BrowserTimeoutError as error:
                    raise BrowserTimeoutError(
                        f"timed out waiting for page load after {self.timeout:g}s"
                    ) from error
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if "method" in message:
                    self._handle_event(message)
            wait_ms = int(request.get("wait_ms") or 0)
            if wait_ms > 0:
                time.sleep(min(wait_ms, int(self.timeout * 1000)))
            dom_result = self.evaluate(
                "document.documentElement ? document.documentElement.outerHTML : ''"
            )
            dom = dom_result.get("value")
            if dom_result.get("exception"):
                self.page_errors.append(f"DOM evaluation failed: {dom_result['exception']}")
                dom = ""
            if not isinstance(dom, str):
                dom = "" if dom is None else str(dom)
            evaluations: dict[str, dict] = {}
            for assertion in request.get("assertions") or []:
                assertion_id = assertion.get("id")
                if not assertion_id:
                    continue
                try:
                    evaluations[assertion_id] = self.evaluate(assertion.get("expression") or "false")
                except (BrowserTimeoutError, BrowserError) as error:
                    evaluations[assertion_id] = {"value": None, "exception": str(error)}
            screenshot = None
            if request.get("capture_screenshot"):
                try:
                    capture = self.call("Page.captureScreenshot", {"format": "png"})
                    raw_data = capture.get("data") or ""
                    if raw_data:
                        try:
                            screenshot = base64.b64decode(raw_data, validate=True)
                        except (binascii.Error, ValueError):
                            screenshot = b""
                    else:
                        screenshot = b""
                except BrowserError as error:
                    self.page_errors.append(f"screenshot capture failed: {error}")
                    screenshot = b""
            self.drain_pending_events()
            return {
                "dom": dom,
                "screenshot": screenshot,
                "console_errors": list(self.console_errors),
                "page_errors": list(self.page_errors),
                "evaluations": evaluations,
            }
        finally:
            self.close()

    def close(self) -> None:
        try:
            if self.websocket is not None:
                self.websocket.close()
        except Exception:
            pass
        finally:
            self.websocket = None
        try:
            if self.process is not None:
                if self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        try:
                            self.process.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            pass
        except Exception:
            pass
        finally:
            try:
                shutil.rmtree(self.profile_dir, ignore_errors=True)
            except Exception:
                pass


def detect_browser(explicit: str | None = None) -> str:
    """Resolve a Chrome/Chromium binary or raise a clear BrowserError."""

    candidates: list[str] = []
    if explicit:
        if os.sep in explicit or (os.altsep and os.altsep in explicit):
            path = Path(explicit)
            if path.is_file():
                return str(path)
            found = shutil.which(explicit)
            if found:
                return found
            raise BrowserError(f"browser binary not found: {explicit}")
        found = shutil.which(explicit)
        if found:
            return found
        raise BrowserError(f"browser binary not found on PATH: {explicit}")
    for env_name in ("VERIFY_LESSON_BROWSER", "CHROME_BIN", "CHROME_PATH", "GOOGLE_CHROME_BIN"):
        value = os.environ.get(env_name)
        if value:
            candidates.append(value)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    candidates.extend([
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ])
    for candidate in candidates:
        if os.sep in candidate:
            if Path(candidate).is_file():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise BrowserError(
        "no Chrome/Chromium browser found; pass --browser <path> or set CHROME_BIN"
    )


def run_chrome_probe(request: dict) -> dict:
    browser = request.get("browser_path") or detect_browser(None)
    session = _ChromeSession(browser, timeout=float(request.get("timeout") or DEFAULT_TIMEOUT_SECONDS))
    return session.probe(request)


# ---------------------------------------------------------------------------
# Verifier orchestration
# ---------------------------------------------------------------------------

def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _check(name: str, passed: bool, details: list[str] | None = None, **extra) -> dict:
    item = {"id": name, "passed": bool(passed)}
    if details:
        item["details"] = list(details)
    item.update(extra)
    return item


def _build_assertions(expect_selectors, expect_texts, expect_selector_texts, expect_js):
    assertions: list[dict] = []
    for index, selector in enumerate(expect_selectors or [], 1):
        assertions.append({
            "id": f"selector-{index}",
            "kind": "selector",
            "target": selector,
            "description": f"DOM selector exists: {selector}",
            "expression": f"Boolean(document.querySelector({json.dumps(selector)}))",
        })
    for index, text in enumerate(expect_texts or [], 1):
        assertions.append({
            "id": f"text-{index}",
            "kind": "text",
            "target": text,
            "description": f"Page text contains: {text}",
            "expression": (
                "Boolean((document.body ? (document.body.innerText || document.body.textContent || '') : '')"
                f".includes({json.dumps(text)}))"
            ),
        })
    for index, raw in enumerate(expect_selector_texts or [], 1):
        if "=" not in raw:
            raise VerificationError(
                f"invalid --expect-selector-text value {raw!r}; expected 'selector=text'"
            )
        selector, text = raw.split("=", 1)
        if not selector.strip():
            raise VerificationError(
                f"invalid --expect-selector-text value {raw!r}; selector cannot be empty"
            )
        assertions.append({
            "id": f"selector-text-{index}",
            "kind": "selector_text",
            "target": raw,
            "description": f"DOM selector {selector} contains text: {text}",
            "expression": (
                f"(() => {{ const el = document.querySelector({json.dumps(selector)}); "
                f"return Boolean(el && ((el.innerText || el.textContent || '').includes({json.dumps(text)}))); }})()"
            ),
        })
    for index, expression in enumerate(expect_js or [], 1):
        if not isinstance(expression, str) or not expression.strip():
            raise VerificationError("--expect-js expression cannot be empty")
        assertions.append({
            "id": f"js-{index}",
            "kind": "js",
            "target": expression,
            "description": f"JavaScript assertion truthy: {expression}",
            "expression": f"(async () => Boolean(await ({expression})))()",
        })
    return assertions


def _evidence_path_value(project_root: Path, evidence_out: Path) -> str:
    resolved = evidence_out.resolve()
    try:
        return resolved.relative_to(project_root).as_posix()
    except ValueError:
        return str(resolved)


def verify_lesson(
    artifact_path,
    *,
    expect_selectors=None,
    expect_texts=None,
    expect_selector_texts=None,
    expect_js=None,
    screenshot_path=None,
    dom_output_path=None,
    evidence_out=None,
    tester: str = "verify_lesson",
    browser_path: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    wait_ms: int = 0,
    project_root=None,
    attach_target: str | None = None,
    attach_standalone: bool = False,
    attach_sources=None,
    attach_request_id: str | None = None,
    command: str | None = None,
    browser_runner=None,
    node_path: str | None = None,
) -> dict:
    """Run lesson artifact verification and return a schema_version 1 evidence object."""

    started = time.monotonic()
    started_at = iso(now_utc())
    artifact = Path(artifact_path)
    root = Path(project_root).resolve() if project_root is not None else SCRIPT_DIR.parent.resolve()
    tester_text = str(tester or "").strip() or "verify_lesson"
    if command is None or not str(command).strip():
        command = shlex.join(["python3", "scripts/verify_lesson.py", str(artifact_path)])
    command = str(command)
    evidence_path = None
    if evidence_out is not None:
        evidence_path = _evidence_path_value(root, Path(evidence_out))

    result = {
        "schema_version": VERIFY_LESSON_SCHEMA_VERSION,
        "status": "failed",
        "command": command,
        "exit_code": 1,
        "tester": tester_text,
        "tested_at": started_at,
        "artifact": str(artifact),
        "artifact_path": str(artifact),
        "file_url": None,
        "checks": [],
        "assertions": [],
        "errors": [],
        "outputs": {},
    }
    if evidence_path:
        result["evidence_path"] = evidence_path
    errors: list[str] = result["errors"]
    checks: list[dict] = result["checks"]

    def finalize() -> dict:
        result["errors"] = errors
        if not errors and all(check.get("passed") for check in checks):
            result["status"] = "passed"
            result["exit_code"] = 0
            summary = (
                f"Verified lesson artifact with {len(result['assertions'])} assertion(s), "
                "rendered DOM result, and required outputs."
            )
            if screenshot_path is not None:
                summary = (
                    f"Verified lesson artifact with {len(result['assertions'])} assertion(s), "
                    "rendered DOM result, and screenshot output."
                )
            result["summary"] = summary
        else:
            result["status"] = "failed"
            result["exit_code"] = 1
            first = errors[0] if errors else "one or more verification checks failed"
            result["summary"] = f"Verification failed: {first}"
        result["tested_at"] = iso(now_utc())
        result["duration_ms"] = int((time.monotonic() - started) * 1000)
        return result

    def write_evidence(result_value: dict) -> None:
        if evidence_out is None:
            return
        output_path = Path(evidence_out)
        _atomic_write_bytes(
            output_path,
            (json.dumps(result_value, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        )
        if not output_path.is_file() or output_path.stat().st_size <= 0:
            raise VerificationError(f"evidence output was not written: {evidence_out}")

    try:
        if not artifact.exists():
            raise VerificationError(f"artifact does not exist: {artifact}")
        if not artifact.is_file():
            raise VerificationError(f"artifact is not a file: {artifact}")
        try:
            html_text = artifact.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise VerificationError(f"artifact could not be read: {error}") from error
        artifact_resolved = artifact.resolve()
        file_url = artifact_resolved.as_uri()
        result["file_url"] = file_url
        result["artifact"] = str(artifact_resolved)
        result["artifact_path"] = str(artifact)
        checks.append(_check("artifact_file", True, [str(artifact_resolved)]))

        parser = _ArtifactParser()
        try:
            parser.feed(html_text)
            parser.close()
        except Exception as error:
            raise VerificationError(f"artifact HTML could not be parsed: {error}") from error

        dependency_report = _validate_local_dependencies(artifact_resolved, parser)
        checks.append(_check(
            "local_dependencies", dependency_report["passed"], dependency_report["details"],
            checked_count=dependency_report["checked_count"],
        ))
        errors.extend(dependency_report["details"])

        js_items = _collect_js_sources(artifact_resolved, parser)
        js_report = _validate_js_syntax(js_items, node_path=node_path, timeout=min(timeout, 10.0))
        checks.append(_check(
            "javascript_syntax", js_report["passed"], js_report["details"],
            checker=js_report["checker"], checked_count=js_report["checked_count"],
        ))
        errors.extend(js_report["details"])

        assertions = _build_assertions(
            expect_selectors, expect_texts, expect_selector_texts, expect_js,
        )

        if not errors:
            request = {
                "artifact_path": str(artifact_resolved),
                "file_url": file_url,
                "timeout": float(timeout),
                "wait_ms": int(wait_ms or 0),
                "capture_screenshot": screenshot_path is not None,
                "assertions": assertions,
                "browser_path": browser_path,
            }
            runner = browser_runner or run_chrome_probe
            if browser_runner is None:
                try:
                    request["browser_path"] = detect_browser(browser_path)
                except BrowserError as error:
                    errors.append(str(error))
                    checks.append(_check("browser", False, [str(error)]))
                    response = None
                else:
                    response = None
            else:
                response = None
            if not errors:
                try:
                    response = runner(request)
                except BrowserTimeoutError as error:
                    errors.append(str(error))
                    checks.append(_check("browser", False, [str(error)], timed_out=True))
                except BrowserError as error:
                    errors.append(str(error))
                    checks.append(_check("browser", False, [str(error)]))
                except Exception as error:  # noqa: BLE001 - report unexpected runner errors
                    message = f"browser runner failed: {error}"
                    errors.append(message)
                    checks.append(_check("browser", False, [message]))
                else:
                    if not isinstance(response, dict):
                        message = "browser runner returned a non-object result"
                        errors.append(message)
                        checks.append(_check("browser", False, [message]))
                        response = None
            if response is not None:
                checks.append(_check("browser", True))
                dom = response.get("dom")
                dom = dom if isinstance(dom, str) else ""
                console_errors = [str(item) for item in (response.get("console_errors") or [])]
                page_errors = [str(item) for item in (response.get("page_errors") or [])]
                evaluations = response.get("evaluations")
                if not isinstance(evaluations, dict):
                    evaluations = {}
                dom_ok = bool(dom.strip())
                checks.append(_check(
                    "dom_output", dom_ok,
                    [] if dom_ok else ["browser DOM result is missing/empty"],
                ))
                if not dom_ok:
                    errors.append("browser DOM result is missing/empty")
                runtime_errors = [f"console error: {item}" for item in console_errors]
                runtime_errors.extend(f"page error: {item}" for item in page_errors)
                checks.append(_check(
                    "console_page_errors", not runtime_errors, runtime_errors,
                    console_errors=console_errors, page_errors=page_errors,
                ))
                errors.extend(runtime_errors)
                assertion_failures: list[str] = []
                for assertion in assertions:
                    assertion_id = assertion["id"]
                    outcome = evaluations.get(assertion_id)
                    passed = False
                    detail = "missing browser result for assertion"
                    if isinstance(outcome, dict):
                        exception = outcome.get("exception")
                        if exception:
                            detail = f"assertion error: {exception}"
                        else:
                            passed = bool(outcome.get("value"))
                            detail = "passed" if passed else "assertion returned falsey"
                    elif isinstance(outcome, bool):
                        passed = outcome
                        detail = "passed" if passed else "assertion returned falsey"
                    entry = {
                        "id": assertion_id,
                        "kind": assertion["kind"],
                        "description": assertion["description"],
                        "passed": passed,
                        "detail": detail,
                    }
                    result["assertions"].append(entry)
                    if not passed:
                        message = f"assertion failed: {assertion['description']} ({detail})"
                        assertion_failures.append(message)
                        errors.append(message)
                checks.append(_check(
                    "assertions", not assertion_failures, assertion_failures,
                    total=len(assertions), failed=len(assertion_failures),
                ))
                if dom_output_path is not None:
                    dom_path = Path(dom_output_path)
                    if not dom_ok:
                        errors.append(f"required DOM output is empty/missing: {dom_output_path}")
                        checks.append(_check("dom_file_output", False, [str(dom_output_path)]))
                    else:
                        try:
                            _atomic_write_bytes(dom_path, dom.encode("utf-8"))
                        except OSError as error:
                            message = f"could not write DOM output {dom_output_path}: {error}"
                            errors.append(message)
                            checks.append(_check("dom_file_output", False, [message]))
                        else:
                            file_ok = dom_path.is_file() and dom_path.stat().st_size > 0
                            checks.append(_check("dom_file_output", file_ok, [str(dom_path)]))
                            if not file_ok:
                                errors.append(f"required DOM output is missing/empty: {dom_output_path}")
                            else:
                                result["outputs"]["dom"] = str(dom_path)
                if screenshot_path is not None:
                    screenshot = response.get("screenshot")
                    if not isinstance(screenshot, (bytes, bytearray)) or len(screenshot) == 0:
                        message = f"required screenshot output is missing/empty: {screenshot_path}"
                        errors.append(message)
                        checks.append(_check("screenshot_output", False, [message]))
                    else:
                        screenshot_path_obj = Path(screenshot_path)
                        try:
                            _atomic_write_bytes(screenshot_path_obj, bytes(screenshot))
                        except OSError as error:
                            message = f"could not write screenshot output {screenshot_path}: {error}"
                            errors.append(message)
                            checks.append(_check("screenshot_output", False, [message]))
                        else:
                            file_ok = (
                                screenshot_path_obj.is_file()
                                and screenshot_path_obj.stat().st_size > 0
                            )
                            checks.append(_check("screenshot_output", file_ok, [str(screenshot_path_obj)]))
                            if not file_ok:
                                errors.append(
                                    f"required screenshot output is missing/empty: {screenshot_path}"
                                )
                            else:
                                result["outputs"]["screenshot"] = str(screenshot_path_obj)
    except VerificationError as error:
        errors.append(str(error))
    except Exception as error:  # noqa: BLE001 - always return structured failure
        errors.append(f"verification error: {error}")

    finalize()

    if evidence_out is not None and result["status"] == "passed":
        try:
            write_evidence(copy.deepcopy(result))
        except Exception as error:
            message = f"evidence output failed: {error}"
            errors.append(message)
            finalize()

    if attach_target and result["status"] == "passed":
        try:
            from study_lib.core import Study

            artifact_resolved = artifact.resolve()
            try:
                relative = artifact_resolved.relative_to(root).as_posix()
            except ValueError as error:
                raise VerificationError(
                    f"artifact must be inside project root {root} to attach"
                ) from error
            study = Study(root)
            attached = study.artifact(
                attach_target, relative, bool(attach_standalone),
                request_id=attach_request_id,
                sources=list(attach_sources) if attach_sources else None,
                test_evidence=copy.deepcopy(result),
            )
            commit = study.last_commit or {}
            generic = verify_commit_postconditions(study, commit)
            result["attach"] = {
                "ok": True,
                "target": attach_target,
                "artifact": relative,
                "content_id": attached.get("content_id"),
                "event_id": attached.get("event_id"),
                "transaction_id": commit.get("transaction_id"),
                "idempotency_key": commit.get("idempotency_key"),
                "replayed": bool(commit.get("replayed")),
                "event_ids": list(commit.get("event_ids") or []),
                "state_version": commit.get("state_version"),
                "postconditions": {
                    **generic,
                    "content_item_exists": study.store.get_content_item(
                        attached.get("content_id")
                    ) is not None,
                },
            }
        except Exception as error:
            message = f"attach failed: {error}"
            errors.append(message)
            result["attach"] = {"ok": False, "target": attach_target, "error": str(error)}
            result["status"] = "failed"
            result["exit_code"] = 1
            finalize()
    elif attach_target:
        result["attach"] = {
            "ok": False, "skipped": True, "target": attach_target,
            "reason": "verification failed",
        }

    finalize()
    if evidence_out is not None:
        try:
            write_evidence(result)
        except Exception as error:
            if not any("evidence output failed" in item for item in errors):
                errors.append(f"evidence output failed: {error}")
            result["status"] = "failed"
            result["exit_code"] = 1
            finalize()
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify a lesson HTML artifact with headless Chrome/Chromium and emit test evidence JSON.",
    )
    parser.add_argument("artifact_path", help="path to the lesson HTML artifact")
    parser.add_argument("--expect-selector", "--selector", dest="expect_selectors", action="append", default=[],
                        help="require a DOM selector to exist (repeatable)")
    parser.add_argument("--expect-text", "--text", dest="expect_texts", action="append", default=[],
                        help="require page text to contain a string (repeatable)")
    parser.add_argument("--expect-selector-text", dest="expect_selector_texts", action="append", default=[],
                        help="require selector text containment as 'selector=text' (repeatable)")
    parser.add_argument("--expect-js", "--assert", dest="expect_js", action="append", default=[],
                        help="require a JavaScript expression to be truthy (repeatable)")
    parser.add_argument("--screenshot", default=None, help="required screenshot PNG output path")
    parser.add_argument("--dom-output", "--dom", dest="dom_output_path", default=None,
                        help="required rendered DOM output path")
    parser.add_argument("--evidence-out", "--output", dest="evidence_out", default=None,
                        help="write the structured result JSON to this path (evidence_path contract)")
    parser.add_argument("--tester", default=os.environ.get("STUDY_TESTER", "verify_lesson"),
                        help="tester identity recorded in test evidence (default: verify_lesson)")
    parser.add_argument("--browser", "--chromium", dest="browser_path", default=None,
                        help="Chrome/Chromium binary path (auto-detected when omitted)")
    parser.add_argument("--node", dest="node_path", default=None,
                        help="node binary path for JavaScript syntax checking (auto-detected when omitted)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS,
                        help="browser timeout in seconds (default: 20)")
    parser.add_argument("--wait-ms", type=int, default=0,
                        help="milliseconds to wait after page load before assertions")
    parser.add_argument("--project-root", default=None,
                        help="project root used for relative evidence paths and --attach-target")
    parser.add_argument("--attach-target", default=None,
                        help="attach passing evidence to this subtopic artifact in a study session")
    parser.add_argument("--standalone", action="store_true",
                        help="attach as standalone activity when --attach-target is used without an active session")
    parser.add_argument("--source", action="append", default=[],
                        help="approved source ID(s) for --attach-target (repeatable/comma)")
    parser.add_argument("--request-id", default=None,
                        help="idempotency key for --attach-target")
    parser.add_argument("--json", action="store_true",
                        help="emit structured JSON on stdout (default; browser logs never contaminate JSON)")
    return parser


def _parse_sources(values) -> list[str]:
    items: list[str] = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items


def main(argv=None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv_list)
    command_text = shlex.join(["python3", "scripts/verify_lesson.py", *argv_list])
    result = verify_lesson(
        args.artifact_path,
        expect_selectors=args.expect_selectors,
        expect_texts=args.expect_texts,
        expect_selector_texts=args.expect_selector_texts,
        expect_js=args.expect_js,
        screenshot_path=args.screenshot,
        dom_output_path=args.dom_output_path,
        evidence_out=args.evidence_out,
        tester=args.tester,
        browser_path=args.browser_path,
        timeout=args.timeout,
        wait_ms=args.wait_ms,
        project_root=args.project_root,
        attach_target=args.attach_target,
        attach_standalone=args.standalone,
        attach_sources=_parse_sources(args.source),
        attach_request_id=args.request_id,
        command=command_text,
        node_path=args.node_path,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("status") == "passed" and result.get("exit_code") == 0 else int(result.get("exit_code") or 1)


if __name__ == "__main__":
    raise SystemExit(main())
