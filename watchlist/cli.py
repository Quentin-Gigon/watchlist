"""The command line: start the server, talk MCP over standard input, or look after the data."""

from __future__ import annotations

import argparse
import getpass
import io
import os
import shutil
import signal
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import List, Optional

from . import __version__, auth, backup, config, mcp
from .app import App
from .db import Database, DatabaseError
from .library import Problem, counts
from .text import plural


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m watchlist",
        description="Watchlist, a small tracker for films, series and documentaries. Without a command it starts the server.",
    )
    parser.add_argument("--version", action="version", version="Watchlist {}".format(__version__))
    parser.add_argument("--data", metavar="FOLDER", help="where the list is stored")
    parser.add_argument("--host", help="address to listen on (default {})".format(config.DEFAULT_HOST))
    parser.add_argument("--port", type=int, help="port to listen on (default {})".format(config.DEFAULT_PORT))
    parser.add_argument(
        "--allow-host",
        metavar="NAME",
        action="append",
        help="also answer to this host name, for example behind a proxy",
    )
    parser.add_argument("--demo", action="store_true", help="show an example list, which is thrown away afterwards")
    parser.add_argument("--verbose", action="store_true", help="log every request")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    commands.add_parser("mcp", help="serve MCP on standard input and output")
    password = commands.add_parser("password", help="set the password")
    password.add_argument("--remove", action="store_true", help="remove the password instead")
    saving = commands.add_parser("backup", help="write a copy of the list")
    saving.add_argument("file", nargs="?", help="a .db file to write (default: the backups folder)")
    restoring = commands.add_parser("restore", help="replace the list with a backup")
    restoring.add_argument("file", help="a .json backup from the settings page, or a .db copy")
    restoring.add_argument("--yes", action="store_true", help="do not ask first")
    return parser


def main(arguments: Optional[List[str]] = None) -> int:
    options = _parser().parse_args(arguments)
    # Files made here are for this account only.
    os.umask(0o077)
    # Started without a window, as pythonw does on Windows, there is nowhere to print to.
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    if isinstance(sys.stdout, io.TextIOWrapper):
        # A folder name that the system cannot print is no reason to stop.
        sys.stdout.reconfigure(errors="replace")
    try:
        if options.demo:
            folder = tempfile.mkdtemp(prefix="watchlist-demo-")
            try:
                return _run(options, folder)
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        return _run(options, options.data)
    except (config.ConfigError, DatabaseError, Problem) as problem:
        print(problem, file=sys.stderr)
        return 1
    except EOFError:
        print("Nobody answered, so nothing was changed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0


def _run(options: argparse.Namespace, data: Optional[str]) -> int:
    settings = config.load(data, options.host, options.port, options.allow_host, options.demo, options.verbose)
    if options.command == "password":
        return _password(settings, options.remove)
    if options.command == "backup":
        return _backup(settings, options.file)
    if options.command == "restore":
        return _restore(settings, options.file, options.yes)
    if options.command == "mcp":
        return _stdio(settings)
    return _serve(settings)


def build(settings: config.Config) -> App:
    """Put the app together and open its data."""
    stop = threading.Event()
    if settings.demo:
        from .demo import DemoSource, fill

        app = App(settings, DemoSource(), stop)
        app.open()
        fill(app)
        return app
    from .sources.open_data import OpenData

    app = App(
        settings,
        OpenData(settings.user_agent, settings.cache, stop, tmdb_token=settings.tmdb_read_access_token),
        stop,
    )
    app.open()
    return app


def _serve(settings: config.Config) -> int:
    from .server import Server

    settings.check()
    app = build(settings)
    try:
        server = Server(app)
    except OSError as error:
        raise config.ConfigError(
            "Cannot use port {} on {} ({}).\nIs Watchlist already running? Another port works too: --port {}".format(
                settings.port, settings.host, error.strerror or error, settings.port + 1
            )
        ) from None
    app.worker.start()
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    everywhere = settings.host in ("0.0.0.0", "::")
    name = "localhost" if everywhere else "[{}]".format(settings.host) if ":" in settings.host else settings.host
    print("Watchlist {} is running at http://{}:{}".format(__version__, name, server.server_port))
    if everywhere and _own_address():
        print("On other devices in your network: http://{}:{}".format(_own_address(), server.server_port))
    print("Data: {}".format("example list, thrown away at the end" if settings.demo else settings.data_dir))
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        app.close()
        server.server_close()
    return 0


def _own_address() -> str:
    """The address of this computer in the home network. A container only knows its own, which helps nobody."""
    if os.path.exists("/.dockerenv"):
        return ""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # Sends nothing. It only makes the system choose a network.
            return str(probe.getsockname()[0])
        except OSError:
            return ""


def _stdio(settings: config.Config) -> int:
    app = build(settings)
    # The protocol is UTF-8 with plain line ends, whatever this system prefers.
    source = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace", newline="\n")
    target = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=True)
    # Anything printed by accident must not end up between the messages.
    sys.stdout = sys.stderr
    app.worker.start()
    try:
        mcp.Stdio(app, source, target).run()
    finally:
        app.close()
    return 0


def _password(settings: config.Config, remove: bool) -> int:
    if remove:
        config.write_config_file(settings.data_dir, {"password_hash": None})
        print("The password is gone. Restart Watchlist if it is running.")
        return 0
    first = getpass.getpass("New password (at least {} characters): ".format(config.MIN_PASSWORD))
    config.check_password_length(first)
    if getpass.getpass("Again: ") != first:
        raise config.ConfigError("The two were not the same. Nothing was changed.")
    config.write_config_file(settings.data_dir, {"password_hash": auth.hash_password(first)})
    print("Password saved. Restart Watchlist if it is running.")
    return 0


def _backup(settings: config.Config, file: Optional[str]) -> int:
    database = Database(settings.database, settings.backups)
    if not settings.database.exists():
        raise config.ConfigError("There is no list yet in {}.".format(settings.data_dir))
    database.prepare()
    target = Path(file).expanduser().resolve() if file else None
    if target and target.exists():
        raise config.ConfigError("{} exists already. Choose another name.".format(target))
    print("Saved {}".format(database.copy_to(target) if target else database.safety_copy("by-hand")))
    return 0


def _restore(settings: config.Config, file: str, sure: bool) -> int:
    path = Path(file).expanduser()
    try:
        data = path.read_bytes()
    except OSError as error:
        raise config.ConfigError("Cannot read {}: {}".format(path, error.strerror)) from None
    database = Database(settings.database, settings.backups)
    database.prepare()
    with database.read() as con:
        total = counts(con)["total"]
    if total and not sure:
        answer = input(
            "This replaces the current list of {}. A copy is kept first. Go on? [y/N] ".format(plural(total, "title"))
        )
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
    if data[:15] == b"SQLite format 3":
        database.replace_with(path)
        with database.read() as con:
            print("{} restored.".format(plural(counts(con)["total"], "title")))
    else:
        print(backup.restore(database, data))
    return 0
