"""The web server: pages, the JSON API behind them, posters and the MCP address.

Every request passes the same gate first: a Host header we know, an Origin that is ours,
and the password if one is set. Only then does it reach a handler.
"""

from __future__ import annotations

import gzip
import hashlib
import ipaddress
import os
import re
import socket
import socketserver
import sqlite3
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Pattern, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from . import api, mcp
from .api import MAX_JSON, Request, Response, as_json
from .app import App
from .auth import SESSION_DAYS, Doorkeeper, TooManyAttempts
from .config import LOOPBACK
from .db import DatabaseError
from .library import Ambiguous, Duplicate, NotFound, Problem
from .sources import SourceBusy, SourceError

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webmanifest": "application/manifest+json",
    ".woff2": "font/woff2",
}
# Addresses inside the app. They all load the same page, which shows the right screen.
PAGES = re.compile(r"/(?:list|rate|add|settings|import|title/\d{1,12})?")
VERSIONED = re.compile(r"/static/([0-9a-f]{12})(/.+)")
COOKIE = "watchlist_session"
MAX_CONNECTIONS = 64
IDLE_SECONDS = 30
MOST_DISCARDED = 100 * 1024 * 1024
# Smaller answers are not worth compressing, and pictures already are.
WORTH_PACKING = 1024
PACKABLE = ("text/", "application/json", "application/manifest+json", "image/svg+xml")

SECURITY_HEADERS = (
    (
        "Content-Security-Policy",
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
        "connect-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    ),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), geolocation=(), microphone=()"),
)


class Refused(Exception):
    """A request that stops at the gate."""

    def __init__(self, status: int, message: str, headers: Tuple[Tuple[str, str], ...] = ()):
        super().__init__(message)
        self.status = status
        self.headers = headers


class Route(NamedTuple):
    method: str
    pattern: Pattern[str]
    run: Callable[[Request], Any]
    limit: int


def _compile(routes: List[Tuple[str, str, Callable[[Request], Any], int]]) -> List[Route]:
    result = []
    for method, path, run, limit in routes:
        pattern = re.sub(r"\{(\w+)\}", lambda m: r"(?P<{}>[\w-]{{1,64}})".format(m.group(1)), path)
        result.append(Route(method, re.compile(pattern), run, limit))
    return result


ROUTES = _compile(api.ROUTES)


def host_name(value: str) -> str:
    """The name in a Host header or an Origin, without the port."""
    text = value.strip().lower()
    if text.startswith("["):
        return text[1:].split("]")[0]
    return text.rsplit(":", 1)[0] if text.count(":") == 1 else text


class Server(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 64
    # On Windows this option would let another program take over the port.
    allow_reuse_address = os.name != "nt"

    def __init__(self, app: App):
        self.app = app
        self.doorkeeper = Doorkeeper(app.config, app.db)
        self.mcp = mcp.Server(app)
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.files = _static_files()
        config = app.config
        self.address_family = socket.AF_INET6 if ":" in config.host else socket.AF_INET
        super().__init__((config.host, config.port), Handler)

    def server_bind(self) -> None:
        # The standard version looks up this computer's full name, which can take many seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self.slots.acquire(timeout=5):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Browsers drop connections all the time. That is not worth a page of log.
        if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout, TimeoutError)):
            traceback.print_exc(file=sys.stderr)

    def allows_host(self, header: str) -> bool:
        """Protection against DNS rebinding: a foreign name pointing here is not served."""
        name = host_name(header)
        config = self.app.config
        if name in LOOPBACK or name in config.allowed_hosts or name == config.host.lower():
            return True
        if config.is_local:
            return False
        # Open to the network, with a password. Plain addresses cannot be rebound.
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True


def _static_files() -> Dict[str, Path]:
    """Only files that were there at the start are ever served."""
    files = {}
    for path in STATIC.rglob("*"):
        if path.is_file() and path.suffix in TYPES and not path.name.startswith("."):
            files["/" + path.relative_to(STATIC).as_posix()] = path
    files.pop("/index.html", None)
    return files


def _version_of(files: Dict[str, Path]) -> str:
    """Changes with every edit of a page, script or style."""
    marks = []
    for name, path in sorted(files.items()):
        about = path.stat()
        marks.append("{} {} {}".format(name, about.st_mtime_ns, about.st_size))
    return hashlib.sha256("\n".join(marks).encode("utf-8")).hexdigest()[:12]


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    server_version = "Watchlist"
    sys_version = ""
    timeout = IDLE_SECONDS

    # Python's own server calls one method per kind of request.
    def do_GET(self) -> None:  # noqa: N802
        self._serve()

    do_HEAD = do_POST = do_PATCH = do_DELETE = do_PUT = do_OPTIONS = do_GET

    def _serve(self) -> None:
        self._body_read = False
        try:
            response = self._respond()
        except Refused as refusal:
            response = as_json({"error": str(refusal)}, refusal.status, refusal.headers)
        except TooManyAttempts as error:
            response = as_json({"error": str(error)}, 429, (("Retry-After", str(error.seconds)),))
        except Ambiguous as error:
            response = as_json({"error": str(error), "matches": error.matches}, error.status)
        except Duplicate as error:
            response = as_json({"error": str(error), "title": error.title}, error.status)
        except Problem as error:
            response = as_json({"error": str(error)}, error.status)
        except SourceBusy as error:
            response = as_json({"error": str(error)}, 503, (("Retry-After", str(error.seconds)),))
        except (SourceError, DatabaseError) as error:
            response = as_json({"error": str(error)}, 502 if isinstance(error, SourceError) else 500)
        except sqlite3.OperationalError:
            traceback.print_exc(file=sys.stderr)
            response = as_json({"error": "The list is busy. Try again in a moment."}, 503)
        except (ConnectionError, socket.timeout, TimeoutError):
            self.close_connection = True
            return
        except Exception:  # noqa: BLE001 - the page gets a plain sentence, the log the details
            traceback.print_exc(file=sys.stderr)
            response = as_json({"error": "Something went wrong. The log has the details."}, 500)
        self._send(response)

    # The gate

    def _respond(self) -> Response:
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or not self.server.allows_host(hosts[0]):
            raise Refused(
                421, "Watchlist does not answer to this address. Add it to WATCHLIST_ALLOWED_HOSTS if it is yours."
            )
        try:
            parts = urlsplit(self.path)
        except ValueError:
            raise Refused(400, "That address is not valid.") from None
        path = unquote(parts.path)
        self._check_origin(hosts[0], path)
        if self.command == "OPTIONS":
            raise Refused(405, "That is not possible here.")
        if path == "/healthz":
            return Response(200, b"ok", "text/plain; charset=utf-8")
        if path == "/mcp":
            return self._mcp()
        if path.startswith(("/api/", "/posters/")):
            return self._api(path, parts.query)
        return self._page(path)

    def _check_origin(self, host: str, path: str) -> None:
        ours = ["{}://{}".format(scheme, host.strip().lower()) for scheme in ("http", "https")]
        if any(origin.strip().lower() not in ours for origin in self.headers.get_all("Origin") or []):
            raise Refused(403, "This request came from another website, so it was not carried out.")
        site = self.headers.get("Sec-Fetch-Site", "same-origin")
        is_page = self.command in ("GET", "HEAD") and not path.startswith(("/api/", "/posters/", "/mcp"))
        if site not in ("same-origin", "none") and not is_page:
            raise Refused(403, "This request came from another website, so it was not carried out.")

    def _token(self) -> Optional[str]:
        # Other programs on this computer share the cookie jar, so theirs may be in here too.
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == COOKIE:
                return value
        return None

    def _has_bearer(self) -> bool:
        kind, _, secret = self.headers.get("Authorization", "").partition(" ")
        return kind.lower() == "bearer" and self.server.doorkeeper.check_password(secret.strip())

    # The body

    def _read_body(self, limit: int) -> bytes:
        if self.headers.get("Transfer-Encoding"):
            raise Refused(411, "Send the length of the request.")
        lengths = self.headers.get_all("Content-Length") or []
        if len(set(lengths)) > 1 or not all(re.fullmatch(r"\d{1,12}", length) for length in lengths):
            raise Refused(400, "The length of the request is not valid.")
        size = int(lengths[0]) if lengths else 0
        if size > limit:
            raise Refused(413, "That is larger than Watchlist accepts ({} MB).".format(max(1, limit // 1024 // 1024)))
        body = self.rfile.read(size) if size else b""
        if len(body) != size:
            raise ConnectionError("The request ended early.")
        self._body_read = True
        return body

    # Answers

    def _mcp(self) -> Response:
        if not self.server.doorkeeper.is_open and not self._has_bearer():
            raise Refused(
                401,
                "Send the Watchlist password as a bearer token.",
                (("WWW-Authenticate", 'Bearer realm="Watchlist"'),),
            )
        if self.command != "POST":
            raise Refused(405, "The MCP address only takes POST requests.", (("Allow", "POST"),))
        if self.headers.get_content_type() != "application/json":
            raise Refused(415, "Send JSON.")
        body = self._read_body(MAX_JSON)
        headers = {name.lower(): value for name, value in self.headers.items()}
        reply = self.server.mcp.http(headers, body)
        return Response(reply.status, reply.body, reply.type)

    def _api(self, path: str, query: str) -> Response:
        keeper = self.server.doorkeeper
        if path == "/api/login" and self.command == "POST":
            return self._login()
        if path == "/api/logout" and self.command == "POST":
            keeper.end_session(self._token())
            return as_json({"ok": True}, headers=(("Set-Cookie", self._cookie("", 0)),))
        if not keeper.is_open and not keeper.has_session(self._token()) and not self._has_bearer():
            raise Refused(401, "Sign in first.")
        command = "GET" if self.command == "HEAD" else self.command
        allowed = []
        for route in ROUTES:
            found = route.pattern.fullmatch(path)
            if not found:
                continue
            if route.method != command:
                allowed.append(route.method)
                continue
            body = self._read_body(route.limit)
            if command in ("POST", "PATCH") and route.limit <= MAX_JSON:
                if body and self.headers.get_content_type() != "application/json":
                    raise Refused(415, "Send JSON.")
            values = {name: entries[-1] for name, entries in parse_qs(query, keep_blank_values=True).items()}
            headers = {name.lower(): value for name, value in self.headers.items()}
            result = route.run(Request(self.server.app, found.groupdict(), values, body, headers))
            return result if isinstance(result, Response) else as_json(result)
        if allowed:
            raise Refused(405, "That is not possible here.", (("Allow", ", ".join(allowed)),))
        raise NotFound("There is nothing at this address.")

    def _login(self) -> Response:
        if self.headers.get_content_type() != "application/json":
            raise Refused(415, "Send JSON.")
        password = Request(self.server.app, {}, {}, self._read_body(MAX_JSON), {}).json().get("password")
        keeper = self.server.doorkeeper
        if keeper.is_open:
            return as_json({"ok": True})
        if not isinstance(password, str) or not keeper.check_password(password):
            raise Refused(401, "That is not the password.")
        cookie = self._cookie(keeper.start_session(), SESSION_DAYS * 24 * 3600)
        return as_json({"ok": True}, headers=(("Set-Cookie", cookie),))

    def _cookie(self, token: str, seconds: int) -> str:
        # Behind a proxy with HTTPS the cookie must never travel without it.
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
        return "{}={}; Path=/; Max-Age={}; HttpOnly; SameSite=Strict{}".format(COOKIE, token, seconds, secure)

    def _page(self, path: str) -> Response:
        if self.command not in ("GET", "HEAD"):
            raise Refused(405, "That is not possible here.", (("Allow", "GET"),))
        files = self.server.files
        # The page asks for /static/<version>/style.css and so on. With the version in the address
        # browsers can keep those files for good, and an update still arrives at once.
        versioned = VERSIONED.fullmatch(path)
        file = files.get(versioned.group(2) if versioned else path)
        status, caching = 200, "no-cache"
        if file:
            data = file.read_bytes()
            if versioned and versioned.group(1) == _version_of(files):
                caching = "public, max-age={}, immutable".format(api.YEAR)
        else:
            file = STATIC / "index.html"
            status = 200 if PAGES.fullmatch(path) else 404
            data = file.read_bytes().replace(b"{version}", _version_of(files).encode("ascii"))
        tag = 'W/"{}"'.format(hashlib.sha256(data).hexdigest()[:24])
        headers = (("Cache-Control", caching), ("ETag", tag))
        if status == 200 and tag in self.headers.get("If-None-Match", ""):
            return Response(304, b"", TYPES[file.suffix], headers)
        return Response(status, data, TYPES[file.suffix], headers)

    def _send(self, response: Response) -> None:
        # An unread body would be taken for the next request on this connection.
        if (
            not self._body_read
            and self.headers.get("Content-Length", "0") != "0"
            or self.headers.get("Transfer-Encoding")
        ):
            self.close_connection = True
        self.send_response(response.status)
        body = response.body
        if response.status not in (204, 304):
            self.send_header("Content-Type", response.type)
            if len(body) >= WORTH_PACKING and response.type.startswith(PACKABLE):
                self.send_header("Vary", "Accept-Encoding")
                if "gzip" in self.headers.get("Accept-Encoding", "").lower():
                    body = gzip.compress(body, 6)
                    self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
        for name, value in response.headers + SECURITY_HEADERS:
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD" and response.status not in (204, 304):
            self.wfile.write(body)
        if self.close_connection:
            self._let_it_finish()

    def _let_it_finish(self) -> None:
        """Take in what is left of a refused upload. Hanging up at once would cut off the answer as well."""
        length = self.headers.get("Content-Length", "")
        if self._body_read or not re.fullmatch(r"\d{1,12}", length):
            return
        left = min(int(length), MOST_DISCARDED)
        until = time.monotonic() + 5
        try:
            self.wfile.flush()
            self.connection.settimeout(2)
            while left > 0 and time.monotonic() < until:
                part = self.rfile.read1(min(left, 65536))
                if not part:
                    return
                left -= len(part)
        except OSError:
            pass

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the name comes from Python
        """Only problems, and never what was searched for or saved."""
        status = str(args[1]) if len(args) > 1 else ""
        if self.server.app.config.verbose or status.startswith("5"):
            line = "{} {} {}".format(getattr(self, "command", "-"), urlsplit(getattr(self, "path", "")).path, status)
            sys.stderr.write(re.sub(r"[^\x20-\x7e]", "?", line) + "\n")

    def version_string(self) -> str:
        return self.server_version
