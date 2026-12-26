"""Reading exports from Letterboxd and IMDb, and plain CSV files.

This module only reads. Matching and saving happen elsewhere, after the person has seen
the preview. Files come from outside, so everything is limited: size, number of rows,
number of files in a ZIP and what those files unpack to.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from .text import clean_line, clean_link, clean_text, match_key, parse_date, parse_reference, parse_year, plural

MAX_UPLOAD = 20 * 1024 * 1024
MAX_UNPACKED = 60 * 1024 * 1024
MAX_FILES = 5000
MAX_ROWS = 20000
MAX_COLUMNS = 200

LETTERBOXD_FILES = ("watched.csv", "ratings.csv", "diary.csv", "reviews.csv", "watchlist.csv")


class ImportProblem(Exception):
    """The file cannot be used. The message is shown to the person as it is."""


@dataclass
class Row:
    """One title from a file."""

    title: str = ""
    year: Optional[int] = None
    kind: Optional[str] = None
    documentary: Optional[bool] = None
    directors: List[str] = field(default_factory=list)
    ids: Dict[str, str] = field(default_factory=dict)
    status: str = "want_to_watch"
    rating: Optional[int] = None
    watched_on: Optional[str] = None
    note: str = ""
    link: str = ""
    added_on: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


class Parsed(NamedTuple):
    format: str
    rows: List[Row]
    notes: List[str]


def read(name: str, data: bytes) -> Parsed:
    """Work out what kind of file this is and read it."""
    if len(data) > MAX_UPLOAD:
        raise ImportProblem("That file is larger than {} MB.".format(MAX_UPLOAD // 1024 // 1024))
    if not data.strip():
        raise ImportProblem("That file is empty.")
    if data[:4] == b"PK\x03\x04" or data[:4] == b"PK\x05\x06":
        parsed = _read_zip(data)
    elif data.lstrip()[:1] in (b"{", b"["):
        raise ImportProblem("That looks like a Watchlist backup. Use “Restore a backup” for it.")
    elif data[:4] in (b"%PDF", b"\x89PNG", b"\xd0\xcf\x11\xe0"):
        raise ImportProblem("That is not a CSV or ZIP file.")
    else:
        parsed = _read_csv(name, data)
    rows = [row for row in parsed.rows if row.title or row.ids]
    if not rows:
        raise ImportProblem("No titles were found in that file.")
    if len(rows) > MAX_ROWS:
        raise ImportProblem("That file has more than {} titles, which is more than Watchlist takes.".format(MAX_ROWS))
    return Parsed(parsed.format, rows, parsed.notes)


# Files


def _read_zip(data: bytes) -> Parsed:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = archive.infolist()
    except Exception:  # Damage makes zipfile raise errors of many kinds, here and in _unpack.
        raise ImportProblem("That ZIP file is damaged. Download it again.") from None
    if len(entries) > MAX_FILES:
        raise ImportProblem("That ZIP holds too many files.")
    wanted: Dict[str, zipfile.ZipInfo] = {}
    others: List[zipfile.ZipInfo] = []
    for entry in entries:
        parts = [part for part in entry.filename.replace("\\", "/").split("/") if part]
        # Letterboxd keeps lists, likes and deleted entries in folders of their own.
        if not parts or entry.is_dir() or "__MACOSX" in parts or parts[-1].startswith("."):
            continue
        if any(part.lower() in ("lists", "likes", "deleted", "orphaned") for part in parts[:-1]) or len(parts) > 2:
            continue
        if parts[-1].lower() in LETTERBOXD_FILES:
            wanted.setdefault(parts[-1].lower(), entry)
        elif parts[-1].lower().endswith(".csv"):
            others.append(entry)
    budget = MAX_UNPACKED
    if wanted:
        tables = {}
        for name, entry in wanted.items():
            text = _unpack(archive, entry, budget)
            budget -= len(text)
            tables[name] = _table(text)
        return _letterboxd(tables)
    others = [entry for entry in others if entry.filename.split("/")[-1].lower() not in ("profile.csv", "comments.csv")]
    if len(others) == 1:
        return _read_csv(others[0].filename.split("/")[-1], _unpack(archive, others[0], budget))
    raise ImportProblem("That ZIP is not a Letterboxd export, and it does not hold a single CSV file either.")


def _unpack(archive: zipfile.ZipFile, entry: zipfile.ZipInfo, limit: int) -> bytes:
    if entry.flag_bits & 0x1:
        raise ImportProblem("That ZIP is protected with a password.")
    try:
        with archive.open(entry) as file:
            # The size written in the ZIP can lie, so count while reading.
            data = file.read(limit + 1)
    except Exception:
        raise ImportProblem("{} in that ZIP cannot be read.".format(clean_line(entry.filename, 80))) from None
    if len(data) > limit:
        raise ImportProblem("That ZIP unpacks to more than Watchlist accepts.")
    return data


def _decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


class Table(NamedTuple):
    columns: List[str]
    rows: List[Dict[str, str]]


def _table(data: bytes) -> Table:
    """Rows as dictionaries with simplified column names: 'Letterboxd URI' becomes 'letterboxduri'."""
    text = _decode(data).replace("\x00", "")
    first = text.lstrip("\r\n").split("\n", 1)[0]
    # Spreadsheets in many countries save with semicolons.
    delimiter = max(",;\t", key=lambda mark: (first.count(mark), mark == ","))
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header: List[str] = []
        for cells in reader:
            if any(cell.strip() for cell in cells):
                if len(cells) > MAX_COLUMNS:
                    raise ImportProblem("That file has more than {} columns.".format(MAX_COLUMNS))
                header = [re.sub(r"[^a-z0-9]", "", cell.casefold()) for cell in cells]
                break
        rows = []
        for cells in reader:
            if len(rows) > MAX_ROWS * 3:
                raise ImportProblem("That file has more rows than Watchlist takes.")
            row = dict.fromkeys(header, "")
            row.update((name, cell.strip()) for name, cell in zip(header, cells) if name)
            if any(row.values()):
                rows.append(row)
    except csv.Error as error:
        raise ImportProblem("That CSV file cannot be read ({}).".format(error)) from None
    if not header:
        raise ImportProblem("That file is empty.")
    return Table(header, rows)


def _read_csv(name: str, data: bytes) -> Parsed:
    table = _table(data)
    columns = set(table.columns)
    lower = name.lower()
    if "letterboxduri" in columns and "name" in columns:
        # Watched and watchlist files look the same inside. Only the name tells them apart.
        if "watcheddate" in columns:
            part = "reviews.csv" if "review" in columns else "diary.csv"
        elif "rating" in columns:
            part = "ratings.csv"
        else:
            part = "watchlist.csv" if "watchlist" in lower else "watched.csv"
        return _letterboxd({part: table})
    if "const" in columns and ("titletype" in columns or "yourrating" in columns):
        return _imdb(table)
    if {"title", "name", "imdbid", "tmdbid", "imdb", "const", "link", "url"} & columns:
        return _generic(table)
    raise ImportProblem(
        "The columns are not ones Watchlist knows. A plain CSV needs at least a Title or an imdbID column."
    )


# Letterboxd


def _stars(text: str) -> Optional[int]:
    """Half to five stars become 1 to 10."""
    try:
        value = float(text.replace(",", "."))
    except ValueError:
        return None
    # Also false for “nan”, which some programs write into empty cells.
    return int(value * 2) if 0.5 <= value <= 5 and (value * 2).is_integer() else None


def _letterboxd(tables: Dict[str, Table]) -> Parsed:
    rows: Dict[Tuple[str, Optional[int], str], Row] = {}
    by_name: Dict[Tuple[str, Optional[int]], List[Row]] = {}

    def entries(name: str) -> List[Dict[str, str]]:
        return tables[name].rows if name in tables else []

    def film(entry: Dict[str, str], address: str = "") -> Optional[Row]:
        title, year = clean_line(entry.get("name")), parse_year(entry.get("year"))
        if not title:
            return None
        name = (match_key(title), year)
        known = by_name.get(name, [])
        # Film addresses tell two films with one name and year apart. Diary addresses are different.
        if address:
            row = rows.get(name + (address,))
            if row:
                return row
        elif known:
            return known[0]
        row = Row(title=title, year=year, kind="film")
        rows[name + (address,)] = row
        by_name.setdefault(name, []).append(row)
        return row

    for entry in entries("watched.csv"):
        row = film(entry, entry.get("letterboxduri", ""))
        if row:
            row.status = "watched"
            row.added_on = parse_date(entry.get("date"))
    for entry in entries("ratings.csv"):
        row = film(entry, entry.get("letterboxduri", ""))
        if row:
            row.status = "watched"
            row.rating = _stars(entry.get("rating", ""))
            row.added_on = row.added_on or parse_date(entry.get("date"))
    for name in ("diary.csv", "reviews.csv"):
        for entry in entries(name):
            row = film(entry)
            if row:
                row.status = "watched"
                watched = parse_date(entry.get("watcheddate"))
                if watched and watched > (row.watched_on or ""):
                    row.watched_on = watched
                if row.rating is None:
                    row.rating = _stars(entry.get("rating", ""))
    skipped = 0
    for entry in entries("watchlist.csv"):
        # Letterboxd removes a film from the watchlist once it is watched, but not always.
        if by_name.get((match_key(clean_line(entry.get("name"))), parse_year(entry.get("year")))):
            skipped += 1
            continue
        row = film(entry, entry.get("letterboxduri", ""))
        if row:
            row.added_on = parse_date(entry.get("date"))
    notes = []
    if skipped:
        notes.append(
            "{} on the Letterboxd watchlist {} also watched, and {} as watched.".format(
                plural(skipped, "film"), "is" if skipped == 1 else "are", "counts" if skipped == 1 else "count"
            )
        )
    return Parsed("Letterboxd", list(rows.values()), notes)


# IMDb

_IMDB_SKIPPED = ("episode", "game", "podcast", "musicvideo")


def _imdb(table: Table) -> Parsed:
    rows, skipped = [], 0
    for entry in table.rows:
        imdb = parse_reference(entry.get("const"))
        if not imdb or imdb.scheme != "imdb":
            continue
        type_name = re.sub(r"[^a-z]", "", entry.get("titletype", "").casefold())
        if any(word in type_name for word in _IMDB_SKIPPED):
            skipped += 1
            continue
        rating = _out_of_ten(entry.get("yourrating", ""))
        rows.append(
            Row(
                title=clean_line(entry.get("title")),
                year=parse_year(entry.get("year")),
                kind="series" if "series" in type_name else "film" if type_name else None,
                directors=_people(entry.get("directors", "")),
                ids={"imdb": imdb.value},
                status="watched" if rating else "want_to_watch",
                rating=rating,
                added_on=parse_date(entry.get("created", "")[:10]) or parse_date(entry.get("daterated", "")[:10]),
            )
        )
    notes = []
    if skipped:
        notes.append("{} left out: single episodes, games and the like.".format(plural(skipped, "row")))
    return Parsed("IMDb", rows, notes)


# Any other CSV

_STATUS_WORDS = {
    "want_to_watch": (
        "want to watch",
        "want",
        "watchlist",
        "to watch",
        "plan to watch",
        "planned",
        "unwatched",
        "todo",
    ),
    "watching": ("watching", "in progress", "started", "current"),
    "watched": ("watched", "seen", "completed", "done", "finished", "yes"),
    "dropped": ("dropped", "abandoned", "stopped", "gave up"),
}
_STATUSES = {re.sub(r"[^a-z]", "", word): status for status, words in _STATUS_WORDS.items() for word in words}


def _people(text: str) -> List[str]:
    return [name for name in (clean_line(part, 120) for part in re.split(r"[,;|]", text)) if name][:10]


def _out_of_ten(text: str) -> Optional[int]:
    found = re.fullmatch(r"(\d{1,2})(?:[.,]0+)?(?:\s*/\s*10)?", text.strip())
    value = int(found.group(1)) if found else 0
    return value if 1 <= value <= 10 else None


def _generic(table: Table) -> Parsed:
    def pick(entry: Dict[str, str], *names: str) -> str:
        return next((entry[name] for name in names if entry.get(name)), "")

    ratings = [entry["rating"] for entry in table.rows if entry.get("rating")]
    halves = [r for r in ratings if re.fullmatch(r"[0-4][.,]5", r)]
    out_of_five = bool(halves) and all(_stars(r) for r in ratings)
    rate: Callable[[str], Optional[int]] = _stars if out_of_five else _out_of_ten
    notes = ["The ratings go up to 5 in half steps, so they were doubled."] if out_of_five else []

    rows, unread_ratings, unknown_status = [], 0, 0
    for entry in table.rows:
        ids: Dict[str, str] = {}
        link = clean_link(pick(entry, "link", "url", "source")) or ""
        for value in (pick(entry, "imdbid", "imdb", "const"), pick(entry, "letterboxduri"), link):
            reference = parse_reference(value)
            if reference and reference.scheme not in ids:
                ids[reference.scheme] = reference.value
        kind_text = re.sub(r"[^a-z]", "", pick(entry, "type", "titletype", "kind").casefold())
        documentary: Optional[bool] = None
        if "documentary" in kind_text or pick(entry, "documentary").casefold() in ("yes", "true", "1", "x"):
            documentary = True
        kind = None
        if re.search(r"series|tv|show", kind_text) and "movie" not in kind_text and "film" not in kind_text:
            kind = "series"
        elif kind_text and kind_text != "documentary":
            kind = "film"
        tmdb = pick(entry, "tmdbid")
        if re.fullmatch(r"\d{1,10}", tmdb) and tmdb != "0":
            ids["tmdb_series" if kind == "series" else "tmdb_film"] = tmdb

        raw_rating = pick(entry, "rating10") or pick(entry, "rating", "yourrating", "myrating")
        rating = _out_of_ten(raw_rating) if pick(entry, "rating10") else rate(raw_rating)
        unread_ratings += bool(raw_rating) and rating is None
        watched_on = parse_date(pick(entry, "watcheddate", "watchedon", "datewatched"))
        status_text = re.sub(r"[^a-z]", "", pick(entry, "status", "state").casefold())
        status = _STATUSES.get(status_text)
        unknown_status += bool(status_text) and not status
        if not status:
            status = "watched" if rating or watched_on else "want_to_watch"
        if status == "want_to_watch":
            # A rating says more than a status that was never updated.
            status = "watched" if rating or watched_on else status
        if status == "watching" and kind != "series":
            status = "want_to_watch" if not rating else "watched"
        rows.append(
            Row(
                title=clean_line(pick(entry, "title", "name")),
                year=parse_year(pick(entry, "year", "releaseyear", "released")),
                kind=kind,
                documentary=documentary,
                directors=_people(pick(entry, "directors", "director")),
                ids=ids,
                status=status,
                rating=rating,
                watched_on=watched_on,
                note=clean_text(pick(entry, "note", "notes", "comment", "comments", "review")),
                link=link,
                added_on=parse_date(pick(entry, "added", "dateadded", "addedon", "created")[:10]),
            )
        )
    if not {"status", "state", "rating", "rating10", "watcheddate"} & set(table.columns):
        notes.append("The file does not say what you have watched, so everything counts as want to watch.")
    if unread_ratings:
        notes.append("{} could not be read and will be left empty.".format(plural(unread_ratings, "rating")))
    if unknown_status:
        notes.append(
            "{} had a status Watchlist does not know. They count as want to watch unless rated.".format(
                plural(unknown_status, "row")
            )
        )
    return Parsed("CSV", rows, notes)
