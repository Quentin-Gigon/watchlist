import gzip
import http.client
import io
import json
import re
import socket
import unittest
import zipfile
from unittest import mock

from watchlist import auth, library, posters
from watchlist.api import TINTS
from watchlist.config import Config, ConfigError
from watchlist.demo import fill
from watchlist.server import host_name
from watchlist.sources import SourceError

from .support import AppCase, ServerCase

PIXEL = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


class Gate(ServerCase):
    """What every request has to pass."""

    def test_only_known_names(self):
        port = self.server.server_port
        for host in ("127.0.0.1:{}".format(port), "localhost:{}".format(port), "LOCALHOST", "[::1]:{}".format(port)):
            with self.subTest(host):
                self.assertEqual(self.ask("GET", "/api/state", headers={"Host": host}).status, 200)
        for host in (
            "evil.example",
            "evil.example:{}".format(port),
            "127.0.0.1.evil.example",
            "10.0.0.5",
            "",
            "localhost.",
            None,
        ):
            for path in ("/", "/api/state", "/mcp", "/healthz", "/app.js"):
                with self.subTest(host, path=path):
                    self.assertEqual(self.ask("GET", path, headers={"Host": host}).status, 421)

    def test_two_names_at_once(self):
        answer = self.raw(
            b"GET /api/state HTTP/1.1\r\nHost: localhost\r\nHost: evil.example\r\nConnection: close\r\n\r\n"
        )
        self.assertIn(b" 421 ", answer.split(b"\r\n")[0])

    def raw(self, request):
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=10) as con:
            con.sendall(request)
            con.shutdown(socket.SHUT_WR)
            return b"".join(iter(lambda: con.recv(65536), b""))

    def test_an_extra_name(self):
        app = self.open_app(allowed_hosts=["films.example"])
        server = self.start(app)
        self.assertEqual(self.ask("GET", "/api/state", headers={"Host": "films.example"}, server=server).status, 200)
        self.assertEqual(self.ask("GET", "/api/state", headers={"Host": "other.example"}, server=server).status, 421)
        same = {"Host": "films.example", "Origin": "https://films.example"}
        self.assertEqual(self.ask("POST", "/api/titles", {"title": "A"}, headers=same, server=server).status, 201)

    def test_other_websites_change_nothing(self):
        port = self.server.server_port
        for headers in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Origin": "http://127.0.0.1:{}".format(port + 1)},
            {"Origin": "http://127.0.0.1"},
            {"Origin": "http://[broken"},
            {"Origin": "file://127.0.0.1:{}".format(port)},
            {"Origin": ""},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ):
            with self.subTest(headers):
                self.assertEqual(self.ask("POST", "/api/titles", {"title": "Planted"}, headers=headers).status, 403)
                self.assertEqual(self.ask("GET", "/api/state", headers=headers).status, 403)
                self.assertEqual(self.ask("POST", "/mcp", {"jsonrpc": "2.0"}, headers=headers).status, 403)
        self.assertEqual(self.rows("SELECT count(*) FROM titles"), [(0,)])
        ours = {"Origin": "http://127.0.0.1:{}".format(port), "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.ask("POST", "/api/titles", {"title": "Mine"}, headers=ours).status, 201)

    def test_a_link_from_another_website_opens_the_page(self):
        self.assertEqual(self.ask("GET", "/list", headers={"Sec-Fetch-Site": "cross-site"}).status, 200)

    def test_a_form_cannot_pretend_to_be_json(self):
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None):
            with self.subTest(kind):
                answer = self.ask("POST", "/api/titles", b'{"title": "Planted"}', headers={"Content-Type": kind})
                self.assertEqual(answer.status, 415)

    def test_names_in_a_host_header(self):
        for value, name in (
            ("a:1", "a"),
            ("A", "a"),
            ("[::1]:80", "::1"),
            ("::1", "::1"),
            ("127.0.0.1:x", "127.0.0.1"),
        ):
            self.assertEqual(host_name(value), name)


class Answers(ServerCase):
    def test_pages(self):
        for path in ("/", "/list", "/rate", "/add", "/settings", "/import", "/title/12", "/list?type=film"):
            with self.subTest(path):
                answer = self.ask("GET", path)
                self.assertEqual((answer.status, answer.headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertEqual(self.ask("GET", "/nothing").status, 404)
        self.assertEqual(self.ask("POST", "/list", {}).status, 405)
        self.assertEqual(self.ask("GET", "/healthz").body, b"ok")

    def test_every_answer_is_locked_down(self):
        for path in ("/", "/api/state", "/nothing", "/api/nothing", "/healthz", "/mcp"):
            with self.subTest(path):
                headers = self.ask("GET", path).headers
                policy = headers["Content-Security-Policy"]
                self.assertIn("default-src 'none'", policy)
                self.assertIn("frame-ancestors 'none'", policy)
                self.assertNotIn("unsafe", policy)
                self.assertNotIn("http", policy)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Referrer-Policy"], "no-referrer")
                self.assertIsNone(headers["Access-Control-Allow-Origin"])
                self.assertNotIn("Python", headers["Server"])

    def test_nothing_outside_the_folder_is_served(self):
        for path in (
            "/../api.py",
            "/..%2fapi.py",
            "/%2e%2e/%2e%2e/README.md",
            "/static/index.html",
            "/..\\api.py",
            "//etc/passwd",
            "/index.html/../../db.py",
            "/.DS_Store",
            "/app.js%00.png",
        ):
            with self.subTest(path):
                answer = self.ask("GET", path)
                self.assertEqual((answer.status, answer.headers["Content-Type"]), (404, "text/html; charset=utf-8"))

    def test_an_address_that_is_no_address(self):
        self.assertIn(self.ask("GET", "//[").status, (400, 404))

    def test_unchanged_pages_are_not_sent_again(self):
        tag = self.ask("GET", "/").headers["ETag"]
        again = self.ask("GET", "/", headers={"If-None-Match": tag})
        self.assertEqual((again.status, again.body), (304, b""))

    def test_only_the_headers(self):
        whole = self.ask("GET", "/")
        head = self.ask("HEAD", "/")
        self.assertEqual(
            (head.status, head.body, head.headers["Content-Length"]), (200, b"", whole.headers["Content-Length"])
        )
        self.assertEqual(self.ask("HEAD", "/api/state").status, 200)

    def test_compressed_when_wanted(self):
        fill(self.app)
        plain = self.ask("GET", "/api/titles")
        packed = self.ask("GET", "/api/titles", headers={"Accept-Encoding": "gzip, deflate"})
        self.assertIsNone(plain.headers["Content-Encoding"])
        self.assertEqual(packed.headers["Content-Encoding"], "gzip")
        self.assertEqual(gzip.decompress(packed.body), plain.body)
        self.assertLess(len(packed.body) * 3, len(plain.body))
        self.assertIsNone(self.ask("GET", "/healthz", headers={"Accept-Encoding": "gzip"}).headers["Content-Encoding"])

    def test_wrong_methods(self):
        answer = self.ask("DELETE", "/api/state")
        self.assertEqual((answer.status, answer.headers["Allow"]), (405, "GET"))
        self.assertEqual(self.ask("OPTIONS", "/api/titles").status, 405)
        self.assertEqual(self.ask("GET", "/api/nothing").status, 404)

    def test_the_length_must_be_right(self):
        for headers, status in (
            ({"Content-Length": "99999999999"}, 413),
            ({"Content-Length": "-1"}, 400),
            ({"Content-Length": "1x"}, 400),
            ({"Transfer-Encoding": "chunked"}, 411),
        ):
            with self.subTest(headers):
                answer = self.ask(
                    "POST", "/api/titles", b"", headers=dict(headers, **{"Content-Type": "application/json"})
                )
                self.assertEqual((answer.status, answer.headers["Connection"]), (status, "close"))

    def test_an_unread_body_is_not_the_next_request(self):
        port = self.server.server_port
        con = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        self.addCleanup(con.close)
        inner = b"DELETE /api/titles/1 HTTP/1.1\r\nHost: localhost\r\n\r\n"
        con.request("POST", "/api/nothing", inner)
        answer = con.getresponse()
        answer.read()
        self.assertEqual((answer.status, answer.headers["Connection"]), (404, "close"))

    def test_one_connection_for_many_requests(self):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(con.close)
        sockets = set()
        for _ in range(3):
            con.request("GET", "/api/state")
            self.assertEqual(json.loads(con.getresponse().read())["counts"]["total"], 0)
            sockets.add(id(con.sock))
        self.assertEqual(len(sockets), 1)

    def test_a_mistake_in_the_app_says_nothing_about_it(self):
        with (
            mock.patch("watchlist.taste.profile", side_effect=RuntimeError("secret path /home/x")),
            mock.patch("sys.stderr", io.StringIO()) as log,
        ):
            answer = self.ask("GET", "/api/taste")
        self.assertEqual(answer.status, 500)
        self.assertNotIn("secret", answer.body.decode())
        self.assertIn("secret path", log.getvalue())


class Api(ServerCase):
    def test_one_title_from_start_to_end(self):
        added = self.good("POST", "/api/titles", {"title": "Heat", "year": 1995, "type": "film", "note": "<b>x</b>"})[
            "title"
        ]
        address = "/api/titles/{}".format(added["id"])
        self.assertEqual(self.good("GET", address)["note"], "<b>x</b>")
        self.assertEqual(self.good("PATCH", address, {"rating": 8})["status"], "watched")
        self.assertEqual(self.good("PATCH", address, {"rating": None})["rating"], None)
        for body, words in (
            ({"rating": 11}, "1 to 10"),
            ({"rating": "8; DROP TABLE titles"}, "1 to 10"),
            ({"status": "seen"}, "status"),
            ({"id": 5}, "id"),
            ({"watched_on": "yesterday"}, "date"),
        ):
            with self.subTest(body):
                answer = self.ask("PATCH", address, body)
                self.assertEqual(answer.status, 400)
                self.assertIn(words.lower(), answer.json()["error"].lower())
        self.assertEqual(self.ask("POST", "/api/titles", {"title": "Heat", "year": 1995}).status, 409)
        self.good("DELETE", address)
        self.assertEqual(self.ask("GET", address).status, 404)
        removed = self.good("GET", "/api/removed")["titles"]
        self.good("POST", "/api/removed/{}".format(removed[0]["id"]))
        self.assertEqual(self.good("GET", "/api/titles")["total"], 1)

    def test_bad_json(self):
        for body in (b"{", b"[]", b'"x"', b"\xff\xfe", b"[" * 100_000):
            with self.subTest(body[:10]):
                answer = self.ask("POST", "/api/titles", body, headers={"Content-Type": "application/json"})
                self.assertEqual(answer.status, 400)

    def test_odd_values(self):
        address = "/api/titles/{}".format(
            self.good("POST", "/api/titles", {"title": "Station Road", "type": "series"})["title"]["id"]
        )
        self.good("POST", address + "/seasons", {"sizes": [3]})
        # Text that was cut in the middle of an emoji.
        self.assertEqual(self.good("PATCH", address, {"note": "Good \ud83c"})["note"], "Good ?")
        self.assertEqual(
            self.good("POST", address + "/episodes", {"season": "1", "episodes": ["2"]})["progress"]["seen"], 1
        )
        for path, body in (
            ("", {"runtime": "²"}),
            ("", {"year": "--5"}),
            ("/episodes", {"season": "²"}),
            ("/episodes", {"season": 1, "episodes": [None]}),
            ("/seasons", {"sizes": ["²"]}),
            ("/identify", {"ids": {"imdb": "\ud800"}}),
        ):
            with self.subTest(body):
                self.assertEqual(self.ask("POST" if path else "PATCH", address + path, body).status, 400)
        self.good("GET", "/api/tonight?exclude=%C2%B2,x,,7")

    def test_numbers_in_addresses(self):
        for path in (
            "/api/titles/0",
            "/api/titles/999999999",
            "/api/titles/abc",
            "/api/titles/1%20OR%201=1",
            "/api/titles/" + "9" * 40,
        ):
            with self.subTest(path):
                self.assertIn(self.ask("GET", path).status, (400, 404))
        for query in ("limit=x", "min_rating=99", "status=nope", "type=book", "sort=password"):
            with self.subTest(query):
                self.assertEqual(self.ask("GET", "/api/titles?" + query).status, 400)

    def test_tonight_and_the_queue(self):
        fill(self.app)
        tonight = self.good("GET", "/api/tonight?minutes=120")
        self.assertEqual(len(tonight["picks"]), 3)
        self.assertTrue(all(pick["runtime"] <= 120 and pick["reason"] for pick in tonight["picks"]))
        queue = self.good("GET", "/api/queue")
        self.assertEqual(len(queue["titles"]), 3)
        first = queue["titles"][0]["id"]
        self.good("POST", "/api/titles/{}/skip".format(first), {})
        self.assertEqual(self.good("GET", "/api/queue")["titles"][-1]["id"], first, "skipped ones come last")

    def test_an_import_over_the_web(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as file:
            file.writestr("watched.csv", "Date,Name,Year,Letterboxd URI\n2024-01-01,Heat,1995,https://boxd.it/x\n")
        headers = {"Content-Type": "application/zip", "X-File-Name": "letterboxd%20export.zip"}
        started = self.good("POST", "/api/imports", archive.getvalue(), headers=headers)
        self.app.worker.start()
        for _ in range(200):
            view = self.good("GET", "/api/imports/{}/rows".format(started["id"]))
            if view["state"] == "ready":
                break
            self.app.stop.wait(0.02)
        self.assertEqual([(r["title"], r["outcome"]) for r in view["rows"]], [("Heat", "missing")])
        self.good("PATCH", "/api/imports/{}/rows/0".format(started["id"]), {"choice": "manual"})
        saved = self.good("POST", "/api/imports/{}/save".format(started["id"]), {})
        self.assertEqual((saved.get("result") or saved)["by_hand"], 1)
        self.assertEqual(self.ask("POST", "/api/imports", b"%PDF-1.4 x", headers=headers).status, 400)
        self.assertEqual(self.ask("GET", "/api/imports/{}".format("0" * 16)).status, 404)

    def test_downloads(self):
        fill(self.app)
        backup = self.ask("GET", "/api/export/backup.json")
        self.assertIn("attachment", backup.headers["Content-Disposition"])
        self.assertEqual(len(backup.json()["titles"]), 28)
        self.assertIn(b"imdbID", self.ask("GET", "/api/export/watched.csv").body.splitlines()[0])
        self.assertEqual(self.ask("GET", "/api/export/secrets.csv").status, 404)
        library_before = self.good("GET", "/api/titles")["titles"]
        with self.app.db.write() as con:
            library.remove_title(con, library_before[0]["id"])
        self.good("POST", "/api/restore", backup.body, headers={"Content-Type": "application/json"})
        self.assertEqual(self.good("GET", "/api/titles")["total"], 28)

    def test_one_colour_per_director(self):
        fill(self.app)
        shown = {entry["title"]: entry["tint"] for entry in self.good("GET", "/api/titles")["titles"]}
        self.assertEqual(len({shown[title] for title in ("Rear Window", "Vertigo", "North by Northwest")}), 1)
        self.assertTrue(set(shown.values()) <= set(range(TINTS)))
        self.assertGreater(len(set(shown.values())), 8)
        [found] = [entry for entry in self.good("GET", "/api/search?q=psycho")["results"] if entry["title"] == "Psycho"]
        self.assertEqual(found["tint"], shown["Vertigo"], "also before it is on the list")

    def test_no_connection(self):
        with (
            mock.patch.object(self.app.source, "search", side_effect=SourceError("Wikidata cannot be reached.")),
            mock.patch("sys.stderr", io.StringIO()) as log,
        ):
            answer = self.ask("GET", "/api/search?q=heat")
        self.assertEqual(log.getvalue(), "GET /api/search 502\n", "the log does not say what was searched for")
        self.assertEqual((answer.status, answer.json()["error"]), (502, "Wikidata cannot be reached."))

    def test_posters(self):
        address = "https://pictures.example/a.png"
        entry = self.good("POST", "/api/titles", {"title": "Heat"})["title"]
        self.assertEqual(entry["poster"], "")
        self.assertEqual(self.ask("GET", "/posters/{}".format(entry["id"])).status, 404)
        with self.app.db.write() as con:
            con.execute("UPDATE titles SET poster = ? WHERE id = ?", (address, entry["id"]))
        local = self.good("GET", "/api/titles/{}".format(entry["id"]))["poster"]
        self.assertEqual(local, "/posters/{}?v={}".format(entry["id"], posters.tag(address)))
        self.assertEqual(self.ask("GET", local).status, 404, "not a host of this source")
        self.app.source.image_hosts = ("pictures.example",)
        self.app.source.image = mock.Mock(return_value=b"<svg onload=alert(1)>")
        self.assertEqual(self.ask("GET", local).status, 404, "not a picture")
        self.app.posters._failed.clear()
        self.app.source.image = mock.Mock(return_value=PIXEL)
        for _ in range(2):
            answer = self.ask("GET", local)
            self.assertEqual((answer.status, answer.headers["Content-Type"], answer.body), (200, "image/png", PIXEL))
        self.assertIn("immutable", answer.headers["Cache-Control"])
        self.assertEqual(self.app.source.image.call_count, 1)


class Password(ServerCase):
    settings = {"password": "correct horse battery"}

    def sign_in(self, password="correct horse battery", **headers):
        return self.ask("POST", "/api/login", {"password": password}, headers=headers)

    def cookie(self):
        return {"Cookie": self.sign_in().headers["Set-Cookie"].split(";")[0]}

    def test_nothing_without_it(self):
        for method, path in (
            ("GET", "/api/state"),
            ("GET", "/api/titles"),
            ("POST", "/api/titles"),
            ("GET", "/posters/1"),
            ("GET", "/api/export/backup.json"),
            ("POST", "/mcp"),
            ("GET", "/api/nothing"),
        ):
            with self.subTest(path):
                self.assertEqual(self.ask(method, path, {} if method == "POST" else None).status, 401)
        self.assertEqual(self.ask("GET", "/").status, 200, "the page itself holds nothing private")
        self.assertEqual(self.ask("GET", "/healthz").status, 200)

    def test_signing_in(self):
        self.assertEqual(self.sign_in("wrong password").status, 401)
        answer = self.sign_in()
        self.assertEqual(answer.status, 200)
        cookie = answer.headers["Set-Cookie"]
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie)
        self.assertNotIn("Secure", cookie)
        self.assertIn("Secure", self.sign_in(**{"X-Forwarded-Proto": "https"}).headers["Set-Cookie"])
        signed_in = {"Cookie": "other=1; " + cookie.split(";")[0]}
        self.assertEqual(self.ask("GET", "/api/state", headers=signed_in).status, 200)
        self.assertEqual(self.ask("POST", "/api/logout", {}, headers=signed_in).status, 200)
        self.assertEqual(self.ask("GET", "/api/state", headers=signed_in).status, 401)

    def test_sessions_are_not_stored_readably(self):
        token = self.cookie()["Cookie"].split("=", 1)[1]
        self.assertNotIn(token, str(self.rows("SELECT * FROM sessions")))
        self.assertGreater(len(token), 40)

    def test_an_expired_session(self):
        cookie = self.cookie()
        with self.app.db.write() as con:
            con.execute("UPDATE sessions SET expires_at = '2020-01-01T00:00:00Z'")
        self.assertEqual(self.ask("GET", "/api/state", headers=cookie).status, 401)

    def test_a_new_password_signs_everyone_out(self):
        cookie = self.cookie()
        self.app.config.password = "another long password"
        self.assertEqual(self.ask("GET", "/api/state", headers=cookie).status, 401)

    def test_programs_send_it_with_every_request(self):
        message = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        right = {"Authorization": "Bearer correct horse battery"}
        self.assertEqual(self.ask("POST", "/mcp", message, headers=right).json()["result"], {})
        self.assertEqual(self.ask("POST", "/mcp", message, headers={"Authorization": "Bearer wrong"}).status, 401)
        refused = self.ask("POST", "/mcp", message, headers=self.cookie())
        self.assertEqual(refused.status, 401, "a browser session does not open the MCP address")
        self.assertIn("Bearer", refused.headers["WWW-Authenticate"])

    def test_guessing_gets_slower(self):
        statuses = [self.sign_in("guess {}".format(n)).status for n in range(7)]
        self.assertEqual((statuses[0], statuses[-1]), (401, 429))
        self.assertGreater(int(self.sign_in("guess").headers["Retry-After"]), 0)
        self.assertEqual(self.sign_in().status, 429, "even the right one has to wait")


class StoredPassword(unittest.TestCase):
    def test_hashing(self):
        with mock.patch.object(auth, "ITERATIONS", 1000):
            stored = auth.hash_password("correct horse")
            self.assertNotEqual(stored, auth.hash_password("correct horse"))
        self.assertTrue(auth.matches("correct horse", stored))
        self.assertFalse(auth.matches("correct horsf", stored))
        for broken in ("", "plain", "pbkdf2_sha256$x$y$z", "md5$1$a$b", "pbkdf2_sha256$0$YQ==$YQ=="):
            self.assertFalse(auth.matches("correct horse", broken))
        self.assertGreaterEqual(auth.ITERATIONS, 600_000)


class Listening(AppCase):
    def test_never_open_to_the_network_without_a_password(self):
        for host in ("0.0.0.0", "::", "192.168.1.5", ""):
            with self.subTest(host), self.assertRaises(ConfigError) as caught:
                Config(self.folder, host=host).check()
            self.assertIn("without a password", str(caught.exception))
        with self.assertRaises(ConfigError):
            Config(self.folder, host="0.0.0.0", password="short").check()
        Config(self.folder, host="0.0.0.0", password="long enough").check()
        for host in ("127.0.0.1", "::1", "localhost"):
            Config(self.folder, host=host).check()


class OpenToTheNetwork(ServerCase):
    settings = {"password": "correct horse battery", "host": "0.0.0.0"}

    def test_addresses_but_no_foreign_names(self):
        for host, status in (
            ("192.168.1.5:8420", 200),
            ("[fd00::1]:8420", 200),
            ("localhost", 200),
            ("evil.example", 421),
        ):
            with self.subTest(host):
                self.assertEqual(self.ask("GET", "/healthz", headers={"Host": host}).status, status)


class Log(ServerCase):
    def test_what_was_searched_for_is_not_logged(self):
        with mock.patch("sys.stderr", io.StringIO()) as log:
            self.ask("GET", "/api/search?q=private")
            self.app.config.verbose = True
            self.ask("GET", "/api/search?q=private")
        self.assertRegex(log.getvalue(), re.compile(r"\AGET /api/search \d+\n\Z"))
