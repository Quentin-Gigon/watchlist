"""Shared by the tests: an app with a data folder of its own, a running server, and a plain HTTP client."""

from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from watchlist.app import App
from watchlist.config import Config
from watchlist.demo import DemoSource
from watchlist.server import Server
from watchlist.sources import Source

ROOT = Path(__file__).resolve().parent.parent
ON_WINDOWS = os.name == "nt"


class AppCase(unittest.TestCase):
    """A fresh, empty list for every test."""

    settings: Dict[str, Any] = {}

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.app = self.open_app(**self.settings)

    def make_source(self) -> Source:
        return DemoSource()

    def open_app(self, **settings: Any) -> App:
        app = App(Config(**{"data_dir": self.folder / "data", "port": 0, **settings}), self.make_source())
        app.open()
        return app

    def rows(self, sql: str, *values: Any) -> List[Tuple[Any, ...]]:
        with self.app.db.read() as con:
            return [tuple(row) for row in con.execute(sql, values)]


class Answer(NamedTuple):
    status: int
    headers: http.client.HTTPMessage
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


class ServerCase(AppCase):
    """The same, with the web server running on a free port."""

    def setUp(self) -> None:
        super().setUp()
        self.server = self.start(self.app)

    def start(self, app: App) -> Server:
        server = Server(app)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()

        def end() -> None:
            app.close()
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(end)
        return server

    def ask(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: Optional[Dict[str, Optional[str]]] = None,
        server: Optional[Server] = None,
    ) -> Answer:
        """One request. A header set to None is not sent at all, not even Host."""
        port = (server or self.server).server_port
        sent: Dict[str, Optional[str]] = {"Host": "127.0.0.1:{}".format(port)}
        data = body
        if body is not None and not isinstance(body, bytes):
            data = json.dumps(body).encode("utf-8")
            sent["Content-Type"] = "application/json"
        sent.update(headers or {})
        if data is not None and "Content-Length" not in sent and "Transfer-Encoding" not in sent:
            sent["Content-Length"] = str(len(data))
        con = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            con.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in sent.items():
                if value is not None:
                    con.putheader(name, value)
            con.endheaders(data)
            answer = con.getresponse()
            return Answer(answer.status, answer.msg, answer.read())
        finally:
            con.close()

    def good(self, method: str, path: str, body: Any = None, **more: Any) -> Any:
        """A request that has to succeed. Returns the decoded answer."""
        answer = self.ask(method, path, body, **more)
        self.assertIn(answer.status, (200, 201), answer.body[:500])
        return answer.json()
