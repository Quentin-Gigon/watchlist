"""SQLite storage: opening the file, upgrading it, and daily backup copies."""

from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List, Optional, Sequence

from .config import make_private_dir, make_private_file
from .text import match_key

KEEP_DAILY = 14
KEEP_SAFETY = 5

# One entry per schema version. Never edit an entry that has been released: add a new one.
MIGRATIONS: List[Sequence[str]] = [
    (
        """
        CREATE TABLE titles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK (kind IN ('film', 'series')),
            documentary INTEGER NOT NULL DEFAULT 0 CHECK (documentary IN (0, 1)),
            title TEXT NOT NULL,
            original_title TEXT NOT NULL DEFAULT '',
            year INTEGER,
            match_key TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('want_to_watch', 'watching', 'watched', 'dropped')),
            rating INTEGER CHECK (rating BETWEEN 1 AND 10),
            watched_on TEXT,
            note TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            runtime INTEGER,
            overview TEXT NOT NULL DEFAULT '',
            poster TEXT NOT NULL DEFAULT '',
            ended INTEGER CHECK (ended IN (0, 1)),
            added_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            refreshed_at TEXT,
            rating_skipped_at TEXT
        )
        """,
        "CREATE INDEX titles_by_status ON titles (status, kind)",
        "CREATE INDEX titles_by_key ON titles (match_key)",
        # Identifiers on other sites. One identifier can only ever belong to one title.
        """
        CREATE TABLE external_ids (
            scheme TEXT NOT NULL,
            value TEXT NOT NULL,
            title_id INTEGER NOT NULL REFERENCES titles (id) ON DELETE CASCADE,
            PRIMARY KEY (scheme, value)
        ) WITHOUT ROWID
        """,
        "CREATE INDEX external_ids_by_title ON external_ids (title_id)",
        # Genres, directors, creators and countries. `ref` is their identifier at the source.
        """
        CREATE TABLE labels (
            title_id INTEGER NOT NULL REFERENCES titles (id) ON DELETE CASCADE,
            type TEXT NOT NULL CHECK (type IN ('genre', 'director', 'creator', 'country')),
            name TEXT NOT NULL,
            position INTEGER NOT NULL,
            ref TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (title_id, type, name)
        ) WITHOUT ROWID
        """,
        "CREATE INDEX labels_by_name ON labels (type, name)",
        # Where each detail came from, field by field. 'you' means typed in by the owner.
        """
        CREATE TABLE provenance (
            title_id INTEGER NOT NULL REFERENCES titles (id) ON DELETE CASCADE,
            field TEXT NOT NULL,
            source TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            credit TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            PRIMARY KEY (title_id, field)
        ) WITHOUT ROWID
        """,
        """
        CREATE TABLE episodes (
            title_id INTEGER NOT NULL REFERENCES titles (id) ON DELETE CASCADE,
            season INTEGER NOT NULL,
            number INTEGER NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            runtime INTEGER,
            aired_on TEXT,
            PRIMARY KEY (title_id, season, number)
        ) WITHOUT ROWID
        """,
        # Kept apart from episodes so refreshing the episode list never loses progress.
        """
        CREATE TABLE seen_episodes (
            title_id INTEGER NOT NULL REFERENCES titles (id) ON DELETE CASCADE,
            season INTEGER NOT NULL,
            number INTEGER NOT NULL,
            seen_at TEXT NOT NULL,
            PRIMARY KEY (title_id, season, number)
        ) WITHOUT ROWID
        """,
        "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
        """
        CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        ) WITHOUT ROWID
        """,
        # Removed titles, kept for a while so a slip can be undone.
        """
        CREATE TABLE removed (
            id INTEGER PRIMARY KEY,
            removed_at TEXT NOT NULL,
            data TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE imports (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            format TEXT NOT NULL,
            state TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT ''
        ) WITHOUT ROWID
        """,
        """
        CREATE TABLE import_rows (
            import_id TEXT NOT NULL REFERENCES imports (id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            data TEXT NOT NULL,
            outcome TEXT NOT NULL DEFAULT 'waiting',
            reason TEXT NOT NULL DEFAULT '',
            candidates TEXT NOT NULL DEFAULT '[]',
            choice TEXT,
            title_id INTEGER,
            PRIMARY KEY (import_id, position)
        ) WITHOUT ROWID
        """,
    ),
]


class DatabaseError(Exception):
    """The data file cannot be used. The message is shown to the person as it is."""


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Database:
    def __init__(self, path: Path, backups: Path, migrations: Optional[List[Sequence[str]]] = None):
        self.path = Path(path)
        self.backups = Path(backups)
        self.migrations = MIGRATIONS if migrations is None else migrations

    # Connections are cheap in SQLite, so each piece of work opens its own. That keeps the
    # web server's threads, the maintenance thread and a separate stdio process independent.
    def connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.create_function("match_key", 1, match_key)
        return con

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        con = self.connect()
        try:
            con.execute("BEGIN")
            yield con
        finally:
            con.close()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        con = self.connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.close()

    def version(self) -> int:
        con = self.connect()
        try:
            return int(con.execute("PRAGMA user_version").fetchone()[0])
        finally:
            con.close()

    def prepare(self) -> None:
        """Create the file if needed and bring an older one up to date."""
        make_private_dir(self.path.parent)
        make_private_dir(self.backups)
        is_new = not self.path.exists()
        latest = len(self.migrations)
        try:
            current = self.version()
        except sqlite3.DatabaseError as error:
            raise DatabaseError("{} is not a Watchlist data file ({}).".format(self.path, error)) from error
        make_private_file(self.path)
        if current > latest:
            raise DatabaseError(
                "This data was saved by a newer version of Watchlist (format {}, this version "
                "knows up to {}).\nUpdate Watchlist and start it again.".format(current, latest)
            )
        if current == latest:
            return
        if not is_new and current > 0:
            self.safety_copy("before-upgrade-{}".format(current))
        con = self.connect()
        try:
            con.execute("PRAGMA journal_mode = WAL")
            for version in range(current, latest):
                con.execute("BEGIN IMMEDIATE")
                try:
                    # Another process may have upgraded the file while this one waited.
                    if int(con.execute("PRAGMA user_version").fetchone()[0]) > version:
                        con.execute("ROLLBACK")
                        continue
                    for statement in self.migrations[version]:
                        con.execute(statement)
                    con.execute("PRAGMA user_version = {}".format(version + 1))
                    con.execute("COMMIT")
                except BaseException:
                    if con.in_transaction:
                        con.execute("ROLLBACK")
                    raise
        finally:
            con.close()

    # Backups

    def copy_to(self, target: Path) -> Path:
        """Write a consistent copy while the app keeps running."""
        make_private_dir(target.parent)
        temporary = target.with_name(target.name + ".tmp")
        if temporary.exists():
            temporary.unlink()
        source = self.connect()
        try:
            copy = sqlite3.connect(str(temporary))
            try:
                source.backup(copy)
                copy.execute("PRAGMA journal_mode = DELETE")
            finally:
                copy.close()
        finally:
            source.close()
        # Apple's SQLite leaves these helper files behind; the copy is complete without them.
        for suffix in ("-wal", "-shm"):
            leftover = temporary.with_name(temporary.name + suffix)
            if leftover.exists():
                leftover.unlink()
        make_private_file(temporary)
        os.replace(temporary, target)
        return target

    def daily_backup(self, today: Optional[dt.date] = None) -> Optional[Path]:
        """Keep one copy per day, for the last fourteen days the app was running."""
        today = today or dt.date.today()
        target = self.backups / "watchlist-{}.db".format(today.isoformat())
        if target.exists():
            return None
        self.copy_to(target)
        self._prune(r"watchlist-\d{4}-\d\d-\d\d\.db", KEEP_DAILY)
        return target

    def safety_copy(self, label: str) -> Path:
        """A copy taken just before something that cannot be undone."""
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = self.copy_to(self.backups / "safety-{}-{}.db".format(stamp, label))
        self._prune(r"safety-.*\.db", KEEP_SAFETY)
        return target

    def _prune(self, pattern: str, keep: int) -> None:
        names = sorted(p.name for p in self.backups.iterdir() if re.fullmatch(pattern, p.name))
        for name in names[:-keep]:
            (self.backups / name).unlink()

    def replace_with(self, source: Path) -> None:
        """Load a backup copy in place of the current data."""
        try:
            check = sqlite3.connect("file:{}?mode=ro".format(_uri_path(source)), uri=True)
            try:
                healthy = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master")}
                version = int(check.execute("PRAGMA user_version").fetchone()[0])
            finally:
                check.close()
        except sqlite3.DatabaseError as error:
            raise DatabaseError("{} is not a Watchlist backup ({}).".format(source, error)) from error
        if not healthy or "titles" not in tables or not 0 < version <= len(self.migrations):
            raise DatabaseError("{} is not a backup this version of Watchlist can use.".format(source))
        self.safety_copy("before-restore")
        incoming = sqlite3.connect(str(source))
        try:
            current = self.connect()
            try:
                incoming.backup(current)
                current.execute("PRAGMA journal_mode = WAL")
            finally:
                current.close()
        finally:
            incoming.close()
        self.prepare()


def _uri_path(path: Path) -> str:
    from urllib.parse import quote

    text = Path(path).resolve().as_posix()
    return quote(text if text.startswith("/") else "/" + text)


def get_setting(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
