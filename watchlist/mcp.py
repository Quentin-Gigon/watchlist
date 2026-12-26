"""The Model Context Protocol, over HTTP and over standard input and output.

Two generations of the protocol are in use. Since revision 2026-07-28 every request says
which version it speaks and nothing is remembered between requests. Older clients open
with an `initialize` handshake. Both are served from the same address, side by side.
The tools themselves are in mcp_tools.py.
"""

from __future__ import annotations

import base64
import binascii
import json
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, TextIO, Tuple, Union

from . import __version__
from .app import App
from .mcp_tools import INSTRUCTIONS, TOOLS, call_tool
from .text import parse_json

MODERN = ("2026-07-28",)
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SUPPORTED = MODERN + LEGACY
# What an older client speaks when it does not say.
UNSTATED = "2025-03-26"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022

_META = "io.modelcontextprotocol/"
_SERVER = {"name": "watchlist", "title": "Watchlist", "version": __version__}
_TOOLS_TTL = 60 * 60 * 1000
MAX_BATCH = 50


class Failure(Exception):
    """A protocol error, as opposed to a tool that could not do what was asked."""

    def __init__(self, code: int, message: str, data: Any = None, status: int = 400):
        super().__init__(message)
        self.code = code
        self.data = data
        self.status = status


class HttpReply(NamedTuple):
    status: int
    body: bytes = b""
    type: str = "application/json"


class Limiter:
    """A generous limit on tool calls, against a client stuck in a loop."""

    def __init__(self, burst: int = 60, per_second: float = 2.0):
        self.burst = float(burst)
        self.per_second = per_second
        self._left = self.burst
        self._at = time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._left = min(self.burst, self._left + (now - self._at) * self.per_second)
            self._at = now
            if self._left < 1:
                return False
            self._left -= 1
            return True


def _is_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool)


def _error(request_id: Any, failure: Failure) -> Dict[str, Any]:
    error: Dict[str, Any] = {"code": failure.code, "message": str(failure)}
    if failure.data is not None:
        error["data"] = failure.data
    message: Dict[str, Any] = {"jsonrpc": "2.0", "error": error}
    if _is_id(request_id):
        message["id"] = request_id
    return message


class Server:
    """Answers one message at a time. Holds no state about clients."""

    def __init__(self, app: App):
        self.app = app
        self.limiter = Limiter()

    # What every transport shares

    @staticmethod
    def check(message: Any) -> Tuple[str, Dict[str, Any], Any]:
        """The method, parameters and id of a message. The id is None for a notification."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise Failure(INVALID_REQUEST, "Every message must be a JSON-RPC 2.0 object.")
        method, params = message.get("method"), message.get("params", {})
        if not isinstance(method, str):
            raise Failure(INVALID_REQUEST, "The message has no method.")
        if not isinstance(params, dict):
            raise Failure(INVALID_PARAMS, "The parameters must be an object.")
        if "id" in message and not _is_id(message["id"]):
            raise Failure(INVALID_REQUEST, "The id must be a string or a whole number.")
        return method, params, message.get("id")

    @staticmethod
    def era(method: str, params: Dict[str, Any], header: str = "") -> str:
        """The protocol version a request is to be served under."""
        if method == "initialize":
            return header if header in LEGACY else UNSTATED
        meta = params.get("_meta")
        stated = meta.get(_META + "protocolVersion") if isinstance(meta, dict) else None
        if stated is None and (method == "server/discover" or header in MODERN):
            raise Failure(
                INVALID_PARAMS,
                "Every request must carry _meta with {0}protocolVersion and {0}clientCapabilities.".format(_META),
            )
        if stated is None:
            return header or UNSTATED
        if stated not in SUPPORTED:
            raise Failure(
                UNSUPPORTED_VERSION,
                "Unsupported protocol version",
                {"supported": list(SUPPORTED), "requested": str(stated)[:40]},
            )
        if stated in MODERN and not isinstance(meta.get(_META + "clientCapabilities"), dict):
            raise Failure(INVALID_PARAMS, "_meta must carry {}clientCapabilities.".format(_META))
        return str(stated)

    def answer(self, method: str, params: Dict[str, Any], version: str) -> Dict[str, Any]:
        """The result of one request."""
        modern = version in MODERN
        if method == "tools/list":
            if params.get("cursor"):
                raise Failure(INVALID_PARAMS, "There is only one page of tools.", status=400 if modern else 200)
            result: Dict[str, Any] = {"tools": [tool.describe() for tool in TOOLS]}
            if modern:
                result.update(ttlMs=_TOOLS_TTL, cacheScope="public")
        elif method == "tools/call":
            result = self._call(params)
        elif modern and method == "server/discover":
            result = {
                "supportedVersions": list(SUPPORTED),
                "capabilities": {"tools": {}},
                "instructions": INSTRUCTIONS,
                "ttlMs": _TOOLS_TTL,
                "cacheScope": "public",
            }
        elif not modern and method == "initialize":
            wanted = params.get("protocolVersion")
            result = {
                "protocolVersion": wanted if wanted in LEGACY else LEGACY[0],
                "capabilities": {"tools": {}},
                "serverInfo": _SERVER,
                "instructions": INSTRUCTIONS,
            }
        elif not modern and method == "ping":
            result = {}
        else:
            raise Failure(METHOD_NOT_FOUND, "Unknown method: {}".format(method[:80]), status=404)
        if modern:
            result["resultType"] = "complete"
            result["_meta"] = {_META + "serverInfo": _SERVER}
        return result

    def _call(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name, arguments = params.get("name"), params.get("arguments")
        if not isinstance(name, str):
            raise Failure(INVALID_PARAMS, "Say which tool to call.")
        if arguments is not None and not isinstance(arguments, dict):
            raise Failure(INVALID_PARAMS, "The arguments must be an object.")
        tool = next((tool for tool in TOOLS if tool.name == name), None)
        if not tool:
            raise Failure(INVALID_PARAMS, "Unknown tool: {}".format(name[:80]))
        if not self.limiter.allow():
            text, failed = "Too many calls in a short time. Wait a few seconds, then try again.", True
        else:
            text, failed = call_tool(self.app, tool, arguments or {})
        return {"content": [{"type": "text", "text": text}], "isError": failed}

    # HTTP

    def http(self, headers: Mapping[str, str], body: bytes) -> HttpReply:
        """Answer one POST. `headers` must have lower-case names."""
        header = (headers.get("mcp-protocol-version") or "").strip()
        request_id = None
        try:
            try:
                message = parse_json(body.decode("utf-8"))
            except (ValueError, RecursionError):
                raise Failure(PARSE_ERROR, "The message is not valid JSON.") from None
            if isinstance(message, list):
                return self._batch(message, header)
            if isinstance(message, dict) and "method" not in message and ("result" in message or "error" in message):
                return HttpReply(202)  # An older client answering a question we never ask.
            if isinstance(message, dict):
                request_id = message.get("id")
            method, params, request_id = self.check(message)
            if request_id is None:
                return HttpReply(202)
            version = self.era(method, params, header)
            if version in MODERN:
                self._check_headers(headers, header, method, params, version)
            elif version not in LEGACY:
                raise Failure(
                    UNSUPPORTED_VERSION,
                    "Unsupported protocol version",
                    {"supported": list(SUPPORTED), "requested": version[:40]},
                )
            if version in MODERN and method == "subscriptions/listen":
                return self._listen(request_id)
            try:
                reply = {"jsonrpc": "2.0", "id": request_id, "result": self.answer(method, params, version)}
                return HttpReply(200, _encode(reply))
            except Failure as failure:
                if version in LEGACY:
                    failure.status = 200  # Older revisions put these errors in an ordinary answer.
                raise
        except Failure as failure:
            return HttpReply(failure.status, _encode(_error(request_id, failure)))
        except Exception:  # noqa: BLE001 - the client gets an answer, the details stay in the log
            traceback.print_exc(file=sys.stderr)
            return HttpReply(500, _encode(_error(request_id, Failure(INTERNAL_ERROR, "Something went wrong."))))

    @staticmethod
    def _check_headers(
        headers: Mapping[str, str], header: str, method: str, params: Dict[str, Any], version: str
    ) -> None:
        """Headers repeat parts of the message for proxies. They have to agree with it."""
        expected = [("mcp-protocol-version", header, version), ("mcp-method", headers.get("mcp-method"), method)]
        if method == "tools/call":
            expected.append(("mcp-name", _plain(headers.get("mcp-name")), params.get("name")))
        for name, given, wanted in expected:
            if not given:
                raise Failure(HEADER_MISMATCH, "Header mismatch: {} is missing".format(name))
            if given != wanted:
                raise Failure(HEADER_MISMATCH, "Header mismatch: {} does not match the message".format(name))

    def _batch(self, messages: List[Any], header: str) -> HttpReply:
        """Several messages at once, which only revision 2025-03-26 allows."""
        if header not in ("", "2025-03-26") or not messages or len(messages) > MAX_BATCH:
            raise Failure(INVALID_REQUEST, "Send one message at a time.")
        replies = [reply for reply in (self.legacy_message(message) for message in messages) if reply]
        return HttpReply(200, _encode(replies)) if replies else HttpReply(202)

    def legacy_message(self, message: Any) -> Optional[Dict[str, Any]]:
        """One message in an old-style batch."""
        request_id = message.get("id") if isinstance(message, dict) else None
        try:
            if isinstance(message, dict) and "method" not in message:
                return None
            method, params, request_id = self.check(message)
            if request_id is None:
                return None
            return {"jsonrpc": "2.0", "id": request_id, "result": self.answer(method, params, UNSTATED)}
        except Failure as failure:
            return _error(request_id, failure)
        except Exception:  # noqa: BLE001 - one bad message must not take the others with it
            traceback.print_exc(file=sys.stderr)
            return _error(request_id, Failure(INTERNAL_ERROR, "Something went wrong."))

    def _listen(self, request_id: Union[str, int]) -> HttpReply:
        """A subscription. Nothing here ever changes on its own, so it is confirmed and closed at once."""
        events = "".join("data: {}\n\n".format(json.dumps(m, ensure_ascii=False)) for m in _subscription(request_id))
        return HttpReply(200, events.encode("utf-8"), "text/event-stream")


def _subscription(request_id: Union[str, int]) -> List[Dict[str, Any]]:
    meta = {_META + "subscriptionId": request_id}
    return [
        {
            "jsonrpc": "2.0",
            "method": "notifications/subscriptions/acknowledged",
            "params": {"_meta": meta, "notifications": {}},
        },
        {"jsonrpc": "2.0", "id": request_id, "result": {"resultType": "complete", "_meta": meta}},
    ]


def _plain(value: Optional[str]) -> Optional[str]:
    """Undo the Base64 form that headers use for anything beyond plain ASCII."""
    if not value or not (value.startswith("=?base64?") and value.endswith("?=")):
        return value
    try:
        return base64.b64decode(value[9:-2], validate=True).decode("utf-8")
    except (binascii.Error, ValueError):
        raise Failure(HEADER_MISMATCH, "Header mismatch: mcp-name cannot be decoded") from None


def _encode(message: Any) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class Stdio:
    """One message per line on standard input, one answer per line on standard output."""

    def __init__(self, app: App, source: TextIO, target: TextIO):
        self.server = Server(app)
        self.source = source
        self.target = target
        self._lock = threading.Lock()
        # Requests being worked on, and whether the client has called them off.
        self._running: Dict[Union[str, int], bool] = {}

    def run(self) -> None:
        """Until the client closes its end."""
        with ThreadPoolExecutor(4) as pool:
            for line in self.source:
                if line.strip():
                    self._receive(line, pool)

    def _receive(self, line: str, pool: ThreadPoolExecutor) -> None:
        try:
            message = parse_json(line)
        except (ValueError, RecursionError):
            self._send(_error(None, Failure(PARSE_ERROR, "The message is not valid JSON.")))
            return
        if isinstance(message, list):
            replies = [reply for reply in map(self.server.legacy_message, message[:MAX_BATCH]) if reply]
            if replies:
                self._send(replies)
            return
        if isinstance(message, dict) and message.get("method") == "notifications/cancelled":
            params = message.get("params")
            cancelled = params.get("requestId") if isinstance(params, dict) else None
            if _is_id(cancelled) and cancelled in self._running:
                self._running[cancelled] = True
            return
        if isinstance(message, dict) and _is_id(message.get("id")):
            self._running[message["id"]] = False
        pool.submit(self._answer, message)

    def _answer(self, message: Any) -> None:
        request_id = message.get("id") if isinstance(message, dict) else None
        replies: List[Dict[str, Any]] = []
        try:
            if isinstance(message, dict) and "method" not in message and ("result" in message or "error" in message):
                return
            method, params, request_id = self.server.check(message)
            if request_id is None:
                return
            version = self.server.era(method, params)
            if version in MODERN and method == "subscriptions/listen":
                replies = _subscription(request_id)
            else:
                replies = [{"jsonrpc": "2.0", "id": request_id, "result": self.server.answer(method, params, version)}]
        except Failure as failure:
            replies = [_error(request_id, failure)]
        except Exception:  # noqa: BLE001 - keep serving; the details go to the log
            traceback.print_exc(file=sys.stderr)
            replies = [_error(request_id, Failure(INTERNAL_ERROR, "Something went wrong."))]
        if _is_id(request_id) and self._running.pop(request_id, False):
            return
        for reply in replies:
            self._send(reply)

    def _send(self, message: Any) -> None:
        with self._lock:
            try:
                self.target.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
                self.target.flush()
            except (BrokenPipeError, ValueError):
                pass  # The client is gone.
