"""A small HTTP client that respects the limits of the free services it calls.

One request at a time per service, a pause between requests, compressed answers, and
Retry-After is always obeyed. Only the hosts listed by the caller can be reached, also
after a redirect.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib
from typing import Any, Callable, Dict, NamedTuple, Optional, Tuple
from urllib.parse import urlencode, urlsplit

from ..text import parse_json, whole_number
from . import SourceBusy, SourceError

MAX_JSON = 48 * 1024 * 1024
TIMEOUT = 25
# How long someone looking at the screen may be kept waiting before being told to try again.
SHORT_WAIT = 4.0
# A page full of posters asks for many pictures at once, and they arrive one after the other.
IMAGE_WAIT = 25.0
# How long background work keeps trying before it gives up for now.
LONG_WAIT = 15 * 60.0


class Service(NamedTuple):
    """One provider with a shared limit, which may be reached under several host names."""

    label: str
    pause: float


class _Lane:
    """The queue in front of one service."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.next_at = 0.0


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed: Callable[[str], bool]):
        self.allowed = allowed

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not self.allowed(newurl):
            raise SourceError("The service sent us to an unexpected address, so the request was stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _Retry(Exception):
    """The request failed in a way that may pass."""

    def __init__(self, message: str, wait: Optional[float] = None, limited: bool = False):
        super().__init__(message)
        self.wait = wait
        self.limited = limited


class Client:
    def __init__(
        self,
        user_agent: str,
        services: Dict[str, Service],
        stop: Optional[threading.Event] = None,
        insecure_hosts: Tuple[str, ...] = (),
        clock: Callable[[], float] = time.monotonic,
        sleep: Optional[Callable[[float], Any]] = None,
    ):
        self.user_agent = user_agent
        self.services = services
        self.stop = stop or threading.Event()
        # Only the tests use this, for a pretend service on this computer.
        self.insecure_hosts = insecure_hosts
        self.clock = clock
        self.sleep = sleep or self.stop.wait
        self._lanes: Dict[Service, _Lane] = {service: _Lane() for service in services.values()}
        self._opener = urllib.request.build_opener(_SafeRedirects(self._is_allowed))

    def _is_allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = parts.netloc.lower()
        return host in self.services and (parts.scheme == "https" or host in self.insecure_hosts)

    def get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        patient: bool = False,
        headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        """Fetch and decode JSON. None means the service has nothing at that address."""
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params, doseq=True)

        def decode(body: bytes) -> Any:
            try:
                return parse_json(body.decode("utf-8"))
            except ValueError:
                raise _Retry("sent an answer that could not be read") from None

        return self._get(url, MAX_JSON, LONG_WAIT if patient else SHORT_WAIT, decode, "application/json", headers)

    def get_bytes(self, url: str, limit: int) -> Optional[bytes]:
        return self._get(url, limit, IMAGE_WAIT, lambda body: body, "image/*")

    def _get(
        self,
        url: str,
        limit: int,
        patience: float,
        decode: Callable[[bytes], Any],
        accept: str,
        headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        if not self._is_allowed(url):
            raise SourceError("That address is not one Watchlist is allowed to open.")
        service = self.services[urlsplit(url).netloc.lower()]
        lane = self._lanes[service]
        give_up_at = self.clock() + patience
        tries = 6 if patience >= LONG_WAIT else 2
        attempt = 0
        while True:
            # The lock is only held while a request runs, never while waiting for the next turn,
            # so background work cannot hold up someone who is searching.
            with lane.lock:
                wait = lane.next_at - self.clock()
                if wait <= 0:
                    attempt += 1
                    lane.next_at = self.clock() + service.pause
                    try:
                        body = self._fetch(url, limit, accept, service.label, headers)
                        return None if body is None else decode(body)
                    except _Retry as problem:
                        if problem.limited:
                            # A limit counts for the whole service, so everyone in the queue waits.
                            wait = problem.wait or 10.0
                            lane.next_at = self.clock() + wait
                        else:
                            wait = problem.wait or min(60.0, 3.0 ** (attempt - 1))
                            if attempt >= tries or self.clock() + wait > give_up_at:
                                raise SourceError(
                                    "{} {}. Try again in a moment.".format(service.label, problem)
                                ) from None
            if self.clock() + wait > give_up_at:
                raise SourceBusy(service.label, wait)
            self.pause(wait)

    def pause(self, seconds: float) -> None:
        self.sleep(seconds)
        if self.stop.is_set():
            raise SourceError("Watchlist is closing.")

    def _fetch(
        self, url: str, limit: int, accept: str, label: str, headers: Optional[Dict[str, str]] = None
    ) -> Optional[bytes]:
        request_headers = {"User-Agent": self.user_agent, "Accept": accept, "Accept-Encoding": "gzip"}
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(
            url,
            headers=request_headers,
        )
        try:
            with self._opener.open(request, timeout=TIMEOUT) as answer:
                body = answer.read(limit + 1)
                if len(body) > limit:
                    raise SourceError("{} sent more than Watchlist accepts.".format(label))
                if (answer.headers.get("Content-Encoding") or "").lower() == "gzip":
                    body = _unzip(body, limit)
                return body
        except urllib.error.HTTPError as error:
            with error:
                wait = retry_after(error.headers.get("Retry-After"))
            if error.code in (404, 410):
                return None
            if error.code == 429 or (error.code == 503 and wait):
                raise _Retry("asked us to slow down", wait, limited=True) from None
            if error.code >= 500:
                raise _Retry("has a problem of its own (error {})".format(error.code), wait) from None
            raise SourceError("{} refused the request (error {}).".format(label, error.code)) from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, ssl.SSLCertVerificationError):
                raise SourceError(CERTIFICATE_HELP) from None
            raise _Retry("cannot be reached") from None
        except (socket.timeout, TimeoutError):
            raise _Retry("took too long to answer") from None
        except (http.client.HTTPException, OSError, zlib.error):
            raise _Retry("broke off the connection") from None


CERTIFICATE_HELP = (
    "Python could not check the service's certificate. On a Mac with Python from python.org, open the "
    "Python folder in Applications and run “Install Certificates.command” once."
)


def _unzip(body: bytes, limit: int) -> bytes:
    """Decompress, stopping at the limit instead of filling the memory."""
    machine = zlib.decompressobj(16 + zlib.MAX_WBITS)
    result = machine.decompress(body, limit + 1)
    if len(result) > limit:
        raise SourceError("The answer was larger than Watchlist accepts.")
    return result


def retry_after(value: Optional[str], now: Optional[dt.datetime] = None) -> Optional[float]:
    """Seconds to wait, from either form the header may take."""
    text = (value or "").strip()
    if not text:
        return None
    seconds = whole_number(text)
    if seconds is not None:
        return float(min(max(seconds, 0), 24 * 3600))
    try:
        moment = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    now = now or dt.datetime.now(dt.timezone.utc)
    return min(max(0.0, (moment - now).total_seconds()), 24 * 3600.0)
