import contextlib
import io
import ipaddress
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from watchlist import REPOSITORY, USER_AGENT, __version__, auth, backup, cli, config, library
from watchlist.db import Database

from .support import ON_WINDOWS, ROOT, AppCase


class CliCase(AppCase):
    def run_cli(self, *arguments, answers=(), secrets=()):
        """The command line without starting a new program. Returns (exit code, output, errors)."""
        out, err = io.StringIO(), io.StringIO()
        env = {k: v for k, v in os.environ.items() if not k.startswith("WATCHLIST_")}
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("builtins.input", side_effect=list(answers)),
            mock.patch("getpass.getpass", side_effect=list(secrets)),
            mock.patch.object(auth, "ITERATIONS", 1000),
            mock.patch("os.umask"),
        ):
            code = cli.main(["--data", str(self.folder / "data"), *arguments])
        return code, out.getvalue(), err.getvalue()

    def add(self, title):
        with self.app.db.write() as con:
            library.add_title(con, {"title": title})


class Commands(CliCase):
    def test_password(self):
        code, out, _ = self.run_cli("password", secrets=["a long enough one", "a long enough one"])
        self.assertEqual(code, 0)
        self.assertNotIn("a long enough one", out)
        path = self.folder / "data" / "config.json"
        stored = json.loads(path.read_text("utf-8"))["password_hash"]
        self.assertNotIn("a long enough one", stored)
        self.assertTrue(auth.matches("a long enough one", stored))
        if not ON_WINDOWS:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.run_cli("password", secrets=["short"])[0], 1)
        self.assertEqual(self.run_cli("password", secrets=["a long enough one", "another long one"])[0], 1)
        self.assertEqual(json.loads(path.read_text("utf-8"))["password_hash"], stored)
        self.run_cli("password", "--remove")
        self.assertNotIn("password_hash", json.loads(path.read_text("utf-8")))

    def test_backup_and_restore(self):
        self.add("Heat")
        target = self.folder / "copy.db"
        self.assertEqual(self.run_cli("backup", str(target))[0], 0)
        self.assertEqual(self.run_cli("backup", str(target))[0], 1, "never overwritten")
        self.add("Later")
        code, out, _ = self.run_cli("restore", str(target), answers=["n"])
        self.assertEqual((code, self.count()), (1, 2))
        code, out, _ = self.run_cli("restore", str(target), answers=["y"])
        self.assertEqual((code, self.count()), (0, 1))
        self.assertIn("1 title restored", out)
        code, _, err = self.run_cli("restore", str(target), answers=[EOFError()])
        self.assertEqual((code, err), (1, "Nobody answered, so nothing was changed.\n"))
        self.assertTrue(any("before-restore" in p.name for p in (self.folder / "data" / "backups").iterdir()))

    def test_restore_a_json_backup(self):
        self.add("Heat")
        with self.app.db.read() as con:
            data = backup.full_backup(con)
        file = self.folder / "copy.json"
        file.write_text(json.dumps(data), "utf-8")
        self.add("Later")
        self.assertEqual(self.run_cli("restore", str(file), "--yes")[0], 0)
        self.assertEqual(self.count(), 1)

    def test_files_that_are_no_backup(self):
        file = self.folder / "x.db"
        for data in (b"", b"hello", b"SQLite format 3\x00" + b"x" * 100, b'{"a": 1}'):
            file.write_bytes(data)
            with self.subTest(data[:20]):
                code, _, err = self.run_cli("restore", str(file), "--yes")
                self.assertEqual(code, 1)
                self.assertNotIn("Traceback", err)
        self.assertEqual(self.run_cli("restore", str(self.folder / "missing"))[0], 1)

    def count(self):
        with Database(self.app.config.database, self.app.config.backups).read() as con:
            return library.counts(con)["total"]


class Settings(unittest.TestCase):
    def test_order(self):
        with tempfile.TemporaryDirectory() as name:
            config.write_config_file(Path(name), {"port": 1111, "allowed_hosts": ["A.example"], "user_agent": "Mine/1"})
            stored = config.load(name, env={})
            self.assertEqual((stored.port, stored.allowed_hosts, stored.user_agent), (1111, ["a.example"], "Mine/1"))
            env = {"WATCHLIST_PORT": "2222", "WATCHLIST_ALLOWED_HOSTS": "b.example, c.example"}
            self.assertEqual(config.load(name, env=env).port, 2222)
            self.assertEqual(config.load(name, port=3333, env=env).port, 3333)
            self.assertEqual(config.load(name, env=env).allowed_hosts, ["a.example", "b.example", "c.example"])
            with self.assertRaises(config.ConfigError):
                config.load(name, env={"WATCHLIST_PORT": "many"})
            (Path(name) / "config.json").write_text("{", "utf-8")
            with self.assertRaises(config.ConfigError):
                config.load(name, env={})

    def test_the_password_can_come_from_a_file(self):
        with tempfile.TemporaryDirectory() as name:
            file = Path(name) / "secret"
            file.write_text("from a file\n", "utf-8")
            self.assertEqual(config.load(name, env={"WATCHLIST_PASSWORD_FILE": str(file)}).password, "from a file")
            with self.assertRaises(config.ConfigError):
                config.load(name, env={"WATCHLIST_PASSWORD_FILE": str(file) + "x"})

    def test_tmdb_token_can_come_from_environment_or_private_config(self):
        with tempfile.TemporaryDirectory() as name:
            self.assertIsNone(config.load(name, env={}).tmdb_read_access_token)
            self.assertEqual(
                config.load(name, env={"WATCHLIST_TMDB_TOKEN": " env-token "}).tmdb_read_access_token,
                "env-token",
            )
            config.write_config_file(Path(name), {"tmdb_read_access_token": "file-token"})
            self.assertEqual(config.load(name, env={}).tmdb_read_access_token, "file-token")
            self.assertEqual(
                config.load(name, env={"WATCHLIST_TMDB_TOKEN": "env-token"}).tmdb_read_access_token,
                "env-token",
            )

    def test_the_usual_places(self):
        home = {"HOME": "/home/a", "USERPROFILE": "/home/a"}
        for platform, env, end in (
            ("darwin", home, "Library/Application Support/Watchlist"),
            ("linux", home, ".local/share/watchlist"),
            ("linux", dict(home, XDG_DATA_HOME="/data"), "/data/watchlist"),
            ("win32", dict(home, LOCALAPPDATA="/local"), "/local/Watchlist"),
            ("linux", dict(home, WATCHLIST_DATA="/elsewhere"), "/elsewhere"),
        ):
            with self.subTest(platform, env=env):
                self.assertTrue(config.default_data_dir(platform, env).as_posix().endswith(end))

    def test_the_address_for_other_devices(self):
        ipaddress.ip_address(cli._own_address() or "127.0.0.1")

    def test_nothing_personal_goes_out_with_requests(self):
        self.assertEqual(USER_AGENT, "Watchlist/{} ({})".format(__version__, REPOSITORY))


class Program(unittest.TestCase):
    """The real thing, started the way the README says."""

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("WATCHLIST_")}
        self.env["WATCHLIST_DATA"] = self.folder
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

    def start(self, *options, cwd=ROOT, program=("-m", "watchlist")):
        process = subprocess.Popen(
            [sys.executable, *program, "--port", str(self.port), *options],
            cwd=str(cwd),
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        def end():
            if process.poll() is None:
                process.kill()
            process.communicate()

        self.addCleanup(end)
        return process

    def get(self, path):
        until = time.monotonic() + 15
        while True:
            try:
                with urllib.request.urlopen("http://127.0.0.1:{}{}".format(self.port, path), timeout=5) as answer:
                    return answer.read()
            except OSError:
                if time.monotonic() > until:
                    raise
                time.sleep(0.05)

    def test_first_start_and_end(self):
        process = self.start()
        state = json.loads(self.get("/api/state"))
        self.assertEqual((state["counts"]["total"], state["demo"], state["version"]), (0, False, __version__))
        self.assertTrue((Path(self.folder) / "watchlist.db").exists())
        if not ON_WINDOWS:
            self.assertEqual((Path(self.folder) / "watchlist.db").stat().st_mode & 0o777, 0o600)
            process.send_signal(signal.SIGTERM)
            out, _ = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, out)
            self.assertIn("is running at http://127.0.0.1:{}".format(self.port).encode(), out)
            self.assertNotIn(b"Traceback", out)

    def test_the_demo_leaves_nothing_behind(self):
        process = self.start("--demo", cwd=self.folder, program=(str(ROOT / "watchlist"),))
        self.assertEqual(json.loads(self.get("/api/state"))["counts"]["total"], 28)
        self.assertEqual(list(Path(self.folder).iterdir()), [], "the real data folder stays untouched")
        if not ON_WINDOWS:
            process.send_signal(signal.SIGINT)
            out, _ = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, out)
            self.assertNotIn(b"Traceback", out)

    def test_a_port_that_is_taken(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", self.port))
            other.listen()
            out, _ = self.start().communicate(timeout=20)
        self.assertIn(b"Is Watchlist already running?", out)
        self.assertNotIn(b"Traceback", out)

    def test_open_to_the_network_only_with_a_password(self):
        process = self.start("--host", "0.0.0.0")
        out, _ = process.communicate(timeout=20)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"without a password", out)

    def test_version_and_help(self):
        for option in ("--version", "--help"):
            out = subprocess.run(
                [sys.executable, "-m", "watchlist", option], cwd=str(ROOT), stdout=subprocess.PIPE, timeout=20
            )
            self.assertEqual(out.returncode, 0)
            self.assertIn(b"Watchlist", out.stdout)
