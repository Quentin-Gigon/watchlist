"""Exports: a CSV that Letterboxd can import, and a full backup that can be restored."""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from . import __version__
from .db import Database, now
from .library import KINDS, STATUSES, Invalid, describe, forget_old_removals
from .text import match_key, parse_date, plural

FORMAT = "watchlist-backup"
FORMAT_VERSION = 1
MAX_BACKUP = 64 * 1024 * 1024
_TITLE_COLUMNS = (
    "id", "kind", "documentary", "title", "original_title", "year", "status", "rating", "watched_on", "note", "link",
    "runtime", "overview", "poster", "ended", "added_at", "updated_at", "refreshed_at", "rating_skipped_at",
)  # fmt: skip
# Everything that belongs to a title, with its columns apart from the title itself.
_PARTS = {
    "external_ids": ("scheme", "value"),
    "labels": ("type", "name", "position", "ref"),
    "provenance": ("field", "source", "url", "credit", "fetched_at"),
    "episodes": ("season", "number", "name", "runtime", "aired_on"),
    "seen_episodes": ("season", "number", "seen_at"),
}


def letterboxd_csv(con: sqlite3.Connection, watchlist: bool) -> str:
    """Films in the columns Letterboxd documents for its importer.

    Letterboxd marks everything in an imported file as watched, so films still to watch go
    into a file of their own, for its watchlist import. Notes are private and stay here.
    Names are written exactly as they are, because an added quote mark would break the match.
    """
    rows = con.execute(
        "SELECT * FROM titles WHERE kind = 'film' AND status = ? ORDER BY match_key, year",
        ("want_to_watch" if watchlist else "watched",),
    ).fetchall()
    target = io.StringIO()
    writer = csv.writer(target, lineterminator="\r\n")
    header = ["imdbID", "tmdbID", "Title", "Year", "Directors"]
    writer.writerow(header if watchlist else header + ["Rating10", "WatchedDate"])
    for entry in describe(con, rows):
        row = [
            entry["ids"].get("imdb", ""),
            entry["ids"].get("tmdb_film", ""),
            entry["title"],
            entry["year"] or "",
            ", ".join(entry["directors"]),
        ]
        writer.writerow(row if watchlist else row + [entry["rating"] or "", entry["watched_on"] or ""])
    return target.getvalue()


def full_backup(con: sqlite3.Connection) -> Dict[str, Any]:
    """Every title with everything stored about it. No password, sessions or settings."""
    titles: Dict[int, Dict[str, Any]] = {}
    for row in con.execute("SELECT * FROM titles ORDER BY id"):
        titles[row["id"]] = {name: row[name] for name in _TITLE_COLUMNS}
        titles[row["id"]].update({part: [] for part in _PARTS})
    for part, columns in _PARTS.items():
        order = "season, number" if "season" in columns else columns[0]
        for row in con.execute("SELECT * FROM {} ORDER BY title_id, {}".format(part, order)):
            titles[row["title_id"]][part].append({name: row[name] for name in columns})
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app_version": __version__,
        "exported_at": now(),
        "titles": list(titles.values()),
    }


def read_backup(data: bytes) -> List[Dict[str, Any]]:
    """Check a backup from top to bottom before anything is touched."""
    if len(data) > MAX_BACKUP:
        raise Invalid("That file is larger than Watchlist accepts.")
    try:
        content = json.loads(data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise Invalid("That is not a Watchlist backup.") from None
    if not isinstance(content, dict) or content.get("format") != FORMAT or not isinstance(content.get("titles"), list):
        raise Invalid("That is not a Watchlist backup.")
    version = content.get("format_version")
    if not isinstance(version, int) or version < 1:
        raise Invalid("That is not a Watchlist backup.")
    if version > FORMAT_VERSION:
        raise Invalid("That backup comes from a newer version. Update Watchlist first.")
    return [_check_title(entry, position) for position, entry in enumerate(content["titles"], 1)]


def _check_title(entry: Any, position: int) -> Dict[str, Any]:
    def broken(what: str) -> Invalid:
        return Invalid("Title {} in that backup is damaged ({}). Nothing was changed.".format(position, what))

    if not isinstance(entry, dict):
        raise broken("not a title")
    clean: Dict[str, Any] = {name: entry.get(name) for name in _TITLE_COLUMNS}
    if not isinstance(clean["title"], str) or not clean["title"].strip():
        raise broken("no name")
    if clean["kind"] not in KINDS or clean["status"] not in STATUSES:
        raise broken("type or status")
    clean["documentary"] = 1 if clean["documentary"] else 0
    for name in ("original_title", "note", "link", "overview", "poster"):
        clean[name] = clean[name] if isinstance(clean[name], str) else ""
    for name, low, high in (
        ("id", 1, 2**53),
        ("year", 1870, 2200),
        ("rating", 1, 10),
        ("runtime", 1, 60000),
        ("ended", 0, 1),
    ):
        value = clean[name]
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high):
            raise broken(name)
    for name in ("link", "poster"):
        if clean[name] and not re.match(r"https?://", clean[name]):
            raise broken(name)
    if clean["watched_on"] is not None and not parse_date(clean["watched_on"]):
        raise broken("watched date")
    for name in ("added_at", "updated_at", "refreshed_at", "rating_skipped_at"):
        if clean[name] is not None and not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", str(clean[name])):
            raise broken(name)
    clean["added_at"] = clean["added_at"] or now()
    clean["updated_at"] = clean["updated_at"] or clean["added_at"]
    clean["match_key"] = match_key(clean["title"])
    for part, columns in _PARTS.items():
        rows = entry.get(part) or []
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise broken(part)
        clean[part] = [_check_part(row, columns, broken, part) for row in rows]
    return clean


def _check_part(row: Dict[str, Any], columns: Any, broken: Any, part: str) -> Dict[str, Any]:
    result = {}
    for name in columns:
        value = row.get(name)
        if name in ("season", "number", "position"):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 100000:
                raise broken(part)
        elif name == "runtime":
            value = value if isinstance(value, int) and not isinstance(value, bool) else None
        elif name == "aired_on":
            value = parse_date(value)
        elif name in ("seen_at", "fetched_at"):
            value = value if isinstance(value, str) else now()
        elif value is None:
            value = ""
        elif not isinstance(value, str):
            raise broken(part)
        result[name] = value
    if part == "labels" and result["type"] not in ("genre", "director", "creator", "country"):
        raise broken(part)
    if result.get("url") and not re.match(r"https?://", str(result["url"])):
        raise broken(part)
    return result


def restore(database: Database, data: bytes) -> str:
    """Replace the whole list with a backup. A copy of the current list is kept first."""
    titles = read_backup(data)
    database.safety_copy("before-restore")
    with database.write() as con:
        con.execute("DELETE FROM titles")
        con.execute("DELETE FROM removed")
        con.execute("DELETE FROM imports")
        try:
            for entry in titles:
                columns = [*_TITLE_COLUMNS, "match_key"]
                cursor = con.execute(
                    "INSERT INTO titles ({}) VALUES ({})".format(", ".join(columns), ", ".join("?" * len(columns))),
                    [entry[name] for name in columns],
                )
                for part, names in _PARTS.items():
                    con.executemany(
                        "INSERT INTO {} (title_id, {}) VALUES (?{})".format(part, ", ".join(names), ", ?" * len(names)),
                        [[cursor.lastrowid] + [row[name] for name in names] for row in entry[part]],
                    )
        except sqlite3.IntegrityError as error:
            raise Invalid("That backup contradicts itself ({}). Nothing was changed.".format(error)) from None
        forget_old_removals(con)
    return "{} restored.".format(plural(len(titles), "title"))


def newest_backup(database: Database) -> Optional[str]:
    """The day of the latest daily copy."""
    if not database.backups.is_dir():
        return None
    days = [p.name[10:20] for p in database.backups.iterdir() if re.fullmatch(r"watchlist-\d{4}-\d\d-\d\d\.db", p.name)]
    return max(days) if days else None
