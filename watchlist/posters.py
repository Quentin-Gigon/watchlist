"""Poster images, fetched once by the server and kept in the cache folder.

The browser only ever talks to Watchlist itself, so no other site learns what is on the list.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Dict, NamedTuple, Optional
from urllib.parse import urlsplit

from .config import make_private_dir, make_private_file
from .sources import Source, SourceError

RETRY_AFTER = 30 * 60
TMDB_IMAGE_KEEP = 150 * 24 * 60 * 60


class Picture(NamedTuple):
    data: bytes
    type: str


def image_type(data: bytes) -> str:
    """The type from the first bytes. Anything else, SVG included, is not accepted."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return ""


def tag(url: str) -> str:
    """Changes with the address, so browsers may keep a picture for good."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


class Posters:
    def __init__(self, source: Source, folder: Path):
        self.source = source
        self.folder = folder
        self._lock = threading.Lock()
        self._busy: Dict[str, threading.Lock] = {}
        self._failed: Dict[str, float] = {}

    def _path(self, url: str, small: bool) -> Path:
        name = hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]
        return self.folder / (name + ("-small" if small else ""))

    def get(self, url: str, small: bool = False) -> Optional[Picture]:
        """The picture, or None when there is none to show."""
        parts = urlsplit(url)
        if not url or parts.netloc.lower() not in self.source.image_hosts:
            return None
        path = self._path(url, small)
        with self._lock:
            busy = self._busy.setdefault(path.name, threading.Lock())
        with busy:
            if parts.netloc.lower() == "image.tmdb.org":
                try:
                    if time.time() - path.stat().st_mtime > TMDB_IMAGE_KEEP:
                        path.unlink()
                except FileNotFoundError:
                    pass
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            if not data:
                failed_at = self._failed.get(path.name)
                if failed_at is not None and time.monotonic() - failed_at < RETRY_AFTER:
                    return None
                data = self._fetch(url, small, path)
        kind = image_type(data)
        return Picture(data, kind) if kind else None

    def _fetch(self, url: str, small: bool, path: Path) -> bytes:
        try:
            data = self.source.image(url, small) or b""
        except SourceError:
            data = b""
        if not image_type(data):
            self._failed[path.name] = time.monotonic()
            return b""
        try:
            make_private_dir(self.folder)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_bytes(data)
            make_private_file(temporary)
            os.replace(temporary, path)
        except OSError:
            pass  # A full disk should not hide the picture that has just arrived.
        return data
