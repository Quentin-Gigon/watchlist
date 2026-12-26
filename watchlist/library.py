"""The list itself: adding, changing, finding and removing titles.

The web pages, the importer and the MCP tools all go through this module, so the rules
about statuses, ratings, duplicates and episodes live in one place.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .db import now
from .sources import Details, Episode, Fact, Named
from .text import (
    FIRST_YEAR,
    LAST_YEAR,
    clean_line,
    clean_link,
    clean_text,
    match_key,
    parse_date,
    plural,
    whole_number,
)

KINDS = ("film", "series")
STATUSES = ("want_to_watch", "watching", "watched", "dropped")
STATUS_NAMES = {
    "want_to_watch": "Want to watch",
    "watching": "Watching",
    "watched": "Watched",
    "dropped": "Dropped",
}
LABEL_FIELDS = {
    "genres": "genre",
    "directors": "director",
    "creators": "creator",
    "countries": "country",
}
SORTS = {
    "recent": "t.added_at DESC, t.id DESC",
    "oldest": "t.added_at ASC, t.id ASC",
    "title": "t.match_key ASC, t.year ASC",
    "year": "t.year IS NULL, t.year DESC, t.match_key ASC",
    "rating": "t.rating IS NULL, t.rating DESC, t.match_key ASC",
    "runtime": "t.runtime IS NULL, t.runtime ASC, t.match_key ASC",
    "watched": "t.watched_on IS NULL, t.watched_on DESC, t.updated_at DESC, t.id DESC",
}
SOURCE_YOU = "you"
KEEP_REMOVED_DAYS = 30
MAX_EPISODES = 20000


class Problem(Exception):
    """Something the person can fix. The message is shown as it is."""

    status = 400


class Invalid(Problem):
    pass


class NotFound(Problem):
    status = 404


class Duplicate(Problem):
    status = 409

    def __init__(self, message: str, title: Dict[str, Any]):
        super().__init__(message)
        self.title = title


class Ambiguous(Problem):
    status = 409

    def __init__(self, message: str, matches: List[Dict[str, Any]]):
        super().__init__(message)
        self.matches = matches


# Checking input


def _whole_number(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return whole_number(value) if isinstance(value, str) else None


def _in_range(value: Any, low: int, high: int, message: str) -> Optional[int]:
    if value is None or value == "":
        return None
    result = _whole_number(value)
    if result is None or not low <= result <= high:
        raise Invalid(message)
    return result


def _names(value: Any, label: str) -> List[Named]:
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        raise Invalid("{} must be a list of names.".format(label))
    names: Dict[str, Named] = {}
    for item in value:
        name, ref = item if isinstance(item, Named) else (item, "")
        name = clean_line(name, 120)
        if name:
            names.setdefault(name.casefold(), Named(name, clean_line(ref, 40)))
    return list(names.values())[:30]


def _choice(value: Any, options: Sequence[str], message: str) -> str:
    if value not in options:
        raise Invalid(message)
    return str(value)


def check_fields(changes: Dict[str, Any]) -> Dict[str, Any]:
    """Turn raw input into values that are safe to store, or explain what is wrong."""
    clean: Dict[str, Any] = {}
    for key, value in changes.items():
        if key == "title":
            clean[key] = clean_line(value)
            if not clean[key]:
                raise Invalid("The title is empty.")
        elif key == "original_title":
            clean[key] = clean_line(value)
        elif key == "type":
            clean["kind"] = _choice(value, KINDS, "The type must be film or series.")
        elif key == "documentary":
            if value not in (True, False):
                raise Invalid("Documentary must be true or false.")
            clean[key] = 1 if value else 0
        elif key == "year":
            clean[key] = _in_range(value, FIRST_YEAR, LAST_YEAR, "The year must be a number such as 1994.")
        elif key == "status":
            clean[key] = _choice(value, STATUSES, "The status must be one of: {}.".format(", ".join(STATUSES)))
        elif key == "rating":
            clean[key] = _in_range(value, 1, 10, "Ratings are whole numbers from 1 to 10.")
        elif key == "watched_on":
            if value in (None, ""):
                clean[key] = None
            else:
                clean[key] = parse_date(value)
                if not clean[key]:
                    raise Invalid("The watched date must look like 2026-12-31.")
                # One day of slack, because the owner may be in a later time zone.
                if clean[key] > (dt.date.today() + dt.timedelta(days=1)).isoformat():
                    raise Invalid("The watched date is in the future.")
        elif key in ("note", "overview"):
            clean[key] = clean_text(value)
        elif key == "link":
            clean[key] = clean_link(value)
            if clean[key] is None:
                raise Invalid("The link must be a web address that starts with http:// or https://.")
        elif key == "runtime":
            clean[key] = _in_range(value, 1, 60000, "The length must be a number of minutes.")
        elif key in LABEL_FIELDS:
            clean[key] = _names(value, key.capitalize())
        else:
            raise Invalid("Unknown field: {}.".format(clean_line(key, 60)))
    return clean


# Reading


def _in_chunks(items: Sequence[int], size: int = 500) -> Iterable[Sequence[int]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _by_title(con: sqlite3.Connection, sql: str, ids: Sequence[int]) -> Dict[int, List[sqlite3.Row]]:
    found: Dict[int, List[sqlite3.Row]] = {}
    for chunk in _in_chunks(ids):
        marks = ",".join("?" * len(chunk))
        for row in con.execute(sql.format(marks), tuple(chunk)):
            found.setdefault(row["title_id"], []).append(row)
    return found


def progress(
    episodes: Sequence[Any], seen: Iterable[Tuple[int, int]], today: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Where the owner is in a series. Specials (season 0) are listed but never counted."""
    today = today or dt.date.today().isoformat()
    seen = set(seen)
    regular = sorted((e for e in episodes if e["season"] > 0), key=lambda e: (e["season"], e["number"]))
    if not regular:
        return {"seen": len(seen), "aired": None, "total": None, "next": None} if seen else None
    dated = [i for i, e in enumerate(regular) if e["aired_on"]]
    last_dated = dated[-1] if dated else len(regular)

    def has_aired(index: int) -> bool:
        aired_on = regular[index]["aired_on"]
        # Episodes without a date at the end of a dated list have been announced, not shown.
        return aired_on <= today if aired_on else index < last_dated

    aired = [i for i in range(len(regular)) if has_aired(i)]
    done = [i for i, e in enumerate(regular) if (e["season"], e["number"]) in seen]
    furthest = done[-1] if done else -1
    finished = set(done)
    waiting = [i for i in aired if i not in finished]
    # Carry on after the furthest episode seen; earlier gaps only come back once that runs out.
    upcoming = next((i for i in waiting if i > furthest), None)
    if upcoming is None:
        upcoming = waiting[0] if waiting else None
    is_out = upcoming is not None
    if upcoming is None:
        upcoming = next((i for i in range(furthest + 1, len(regular)) if not has_aired(i)), None)
    following = None
    if upcoming is not None:
        episode = regular[upcoming]
        following = {
            "season": episode["season"],
            "number": episode["number"],
            "name": episode["name"],
            "runtime": episode["runtime"],
            "aired_on": episode["aired_on"],
            "out": is_out,
        }
    return {
        "seen": len(done),
        "aired": len(aired),
        "total": len(regular),
        "next": following,
    }


def describe(con: sqlite3.Connection, rows: Sequence[sqlite3.Row]) -> List[Dict[str, Any]]:
    """Turn stored rows into the plain dictionaries the rest of the app uses."""
    ids = [row["id"] for row in rows]
    labels = _by_title(con, "SELECT title_id, type, name FROM labels WHERE title_id IN ({}) ORDER BY position", ids)
    external = _by_title(con, "SELECT title_id, scheme, value FROM external_ids WHERE title_id IN ({})", ids)
    series = [row["id"] for row in rows if row["kind"] == "series"]
    episodes = _by_title(
        con, "SELECT title_id, season, number, name, runtime, aired_on FROM episodes WHERE title_id IN ({})", series
    )
    seen = _by_title(con, "SELECT title_id, season, number FROM seen_episodes WHERE title_id IN ({})", series)

    result = []
    for row in rows:
        names: Dict[str, List[str]] = {field: [] for field in LABEL_FIELDS}
        for label in labels.get(row["id"], ()):
            names[label["type"] + "s" if label["type"] != "country" else "countries"].append(label["name"])
        entry: Dict[str, Any] = {
            "id": row["id"],
            "title": row["title"],
            # Only worth showing when it is another name.
            "original_title": "" if match_key(row["original_title"]) == row["match_key"] else row["original_title"],
            "year": row["year"],
            "type": row["kind"],
            "documentary": bool(row["documentary"]),
            "status": row["status"],
            "rating": row["rating"],
            "watched_on": row["watched_on"],
            "note": row["note"],
            "link": row["link"],
            "runtime": row["runtime"],
            "overview": row["overview"],
            "poster": row["poster"],
            "added_at": row["added_at"],
            "ids": {e["scheme"]: e["value"] for e in external.get(row["id"], ())},
        }
        entry.update(names)
        if row["kind"] == "series":
            entry["ended"] = None if row["ended"] is None else bool(row["ended"])
            entry["progress"] = progress(
                episodes.get(row["id"], []),
                ((s["season"], s["number"]) for s in seen.get(row["id"], ())),
            )
        result.append(entry)
    return result


def get_title(con: sqlite3.Connection, title_id: int) -> Dict[str, Any]:
    row = con.execute("SELECT * FROM titles WHERE id = ?", (title_id,)).fetchone()
    if not row:
        raise NotFound("There is no title with id {} in the list.".format(title_id))
    return describe(con, [row])[0]


def first_titles(con: sqlite3.Connection) -> Dict[str, int]:
    """The number of the first title by each director or creator."""
    rows = con.execute(
        "SELECT name, min(title_id) AS first FROM labels WHERE type IN ('director', 'creator') GROUP BY name"
    )
    return {row["name"]: row["first"] for row in rows}


def get_details(con: sqlite3.Connection, title_id: int) -> Dict[str, Any]:
    """One title with its seasons and the source of each detail."""
    entry = get_title(con, title_id)
    entry["sources"] = [
        dict(row)
        for row in con.execute(
            "SELECT field, source, url, credit, fetched_at FROM provenance WHERE title_id = ? ORDER BY field",
            (title_id,),
        )
    ]
    if entry["type"] == "series":
        seen = {
            (row["season"], row["number"])
            for row in con.execute("SELECT season, number FROM seen_episodes WHERE title_id = ?", (title_id,))
        }
        seasons: Dict[int, Dict[str, Any]] = {}
        for row in con.execute(
            "SELECT season, number, name, runtime, aired_on FROM episodes WHERE title_id = ? ORDER BY season, number",
            (title_id,),
        ):
            season = seasons.setdefault(row["season"], {"season": row["season"], "episodes": []})
            season["episodes"].append(
                {
                    "number": row["number"],
                    "name": row["name"],
                    "runtime": row["runtime"],
                    "aired_on": row["aired_on"],
                    "seen": (row["season"], row["number"]) in seen,
                }
            )
        entry["seasons"] = [seasons[key] for key in sorted(seasons, key=lambda s: (s == 0, s))]
    return entry


def _contains(text: Any) -> str:
    """A LIKE pattern for “has this somewhere in it”, with wildcards taken literally."""
    key = match_key(str(text))
    for character in ("\\", "%", "_"):
        key = key.replace(character, "\\" + character)
    return "%" + key + "%"


def _words(text: Any) -> List[str]:
    """What to look for, word by word, so that “strangelove kubrick 1964” finds the film."""
    words = match_key(str(text or "")).split()[:12]
    return [word for word in words if word not in ("the", "a", "an")] or words


def find_titles(con: sqlite3.Connection, filters: Dict[str, Any]) -> Dict[str, Any]:
    """Filter, sort and page through the list."""
    where: List[str] = []
    values: List[Any] = []

    def match(condition: str, *args: Any) -> None:
        where.append(condition)
        values.extend(args)

    if filters.get("status"):
        match("t.status = ?", _choice(filters["status"], STATUSES, "Unknown status."))
    if filters.get("type"):
        match("t.kind = ?", _choice(filters["type"], KINDS, "The type must be film or series."))
    if filters.get("documentary") is not None:
        match("t.documentary = ?", 1 if filters["documentary"] else 0)
    if filters.get("rated") is not None:
        match("t.rating IS NOT NULL" if filters["rated"] else "t.rating IS NULL")
    if filters.get("min_rating"):
        match("t.rating >= ?", _in_range(filters["min_rating"], 1, 10, "Ratings go from 1 to 10."))
    for key, label in (("genre", "genre"), ("country", "country")):
        if filters.get(key):
            match(
                "EXISTS (SELECT 1 FROM labels l WHERE l.title_id = t.id AND l.type = ? AND match_key(l.name) = ?)",
                label,
                match_key(str(filters[key])),
            )
    if filters.get("director"):
        match(
            "EXISTS (SELECT 1 FROM labels l WHERE l.title_id = t.id AND l.type IN ('director', 'creator') "
            "AND match_key(l.name) LIKE ? ESCAPE '\\')",
            _contains(filters["director"]),
        )
    for word in _words(filters.get("text")):
        pattern = _contains(word)
        match(
            "(t.match_key LIKE ? ESCAPE '\\' OR match_key(t.original_title) LIKE ? ESCAPE '\\' OR t.year = ? OR EXISTS "
            "(SELECT 1 FROM labels l WHERE l.title_id = t.id AND l.type IN ('director', 'creator') "
            "AND match_key(l.name) LIKE ? ESCAPE '\\'))",
            pattern,
            pattern,
            word,
            pattern,
        )

    unknown_length = 0
    base = " AND ".join(where) or "1"
    if filters.get("max_minutes"):
        limit = _in_range(filters["max_minutes"], 1, 60000, "The time available must be a number of minutes.")
        unknown_length = con.execute(
            "SELECT count(*) FROM titles t WHERE {} AND t.runtime IS NULL".format(base), values
        ).fetchone()[0]
        match("t.runtime <= ?", limit)

    condition = " AND ".join(where) or "1"
    order = SORTS.get(filters.get("sort") or "recent")
    if not order:
        raise Invalid("Sort must be one of: {}.".format(", ".join(SORTS)))
    limit = _in_range(filters.get("limit") or 50, 1, 500, "The page size must be from 1 to 500.") or 50
    offset = _in_range(filters.get("offset") or 0, 0, 10**9, "The offset must be 0 or more.") or 0
    total = con.execute("SELECT count(*) FROM titles t WHERE {}".format(condition), values).fetchone()[0]
    rows = con.execute(
        "SELECT t.* FROM titles t WHERE {} ORDER BY {} LIMIT ? OFFSET ?".format(condition, order),
        values + [limit, offset],
    ).fetchall()
    return {
        "total": total,
        "offset": offset,
        "titles": describe(con, rows),
        "unknown_length": unknown_length,
    }


def resolve(
    con: sqlite3.Connection, title_id: Optional[int] = None, title: Optional[str] = None, year: Optional[int] = None
) -> Dict[str, Any]:
    """Find the one title the caller means. Several matches are returned, never guessed."""
    if title_id is not None:
        return get_title(con, title_id)
    name = clean_line(title)
    if not name:
        raise Invalid("Say which title, by id or by name.")
    key = match_key(name)
    rows = con.execute(
        "SELECT * FROM titles WHERE match_key = ? OR match_key(original_title) = ? ORDER BY year", (key, key)
    ).fetchall()
    if not rows:
        rows = con.execute(
            "SELECT * FROM titles WHERE match_key LIKE ? ESCAPE '\\' "
            "OR match_key(original_title) LIKE ? ESCAPE '\\' ORDER BY match_key LIMIT 12",
            (_contains(name), _contains(name)),
        ).fetchall()
        close = [row for row in rows if year is None or row["year"] == year]
        if close:
            raise Ambiguous(
                "Nothing in the list is called exactly “{}”. These come close; call again with an id.".format(name),
                describe(con, close),
            )
        raise NotFound("“{}” is not in the list.".format(name))
    if year is not None:
        same_year = [row for row in rows if row["year"] == year]
        if not same_year:
            raise Ambiguous(
                "“{}” is in the list, but not from {}. Call again with an id.".format(name, year), describe(con, rows)
            )
        rows = same_year
    if len(rows) > 1:
        raise Ambiguous(
            "{} titles in the list are called “{}”. Call again with an id.".format(len(rows), name), describe(con, rows)
        )
    return describe(con, rows)[0]


def counts(con: sqlite3.Connection) -> Dict[str, Any]:
    by_status = {status: 0 for status in STATUSES}
    by_type = {"film": 0, "series": 0, "documentary": 0}
    for row in con.execute(
        "SELECT status, kind, documentary, count(*) AS n FROM titles GROUP BY status, kind, documentary"
    ):
        by_status[row["status"]] += row["n"]
        by_type[row["kind"]] += row["n"]
        if row["documentary"]:
            by_type["documentary"] += row["n"]
    numbers = con.execute(
        "SELECT count(rating) AS rated, coalesce(sum(status = 'watched' AND rating IS NULL), 0) AS to_rate FROM titles"
    ).fetchone()
    return {
        "total": sum(by_status.values()),
        "status": by_status,
        "type": by_type,
        "rated": numbers["rated"],
        "to_rate": numbers["to_rate"],
    }


def genres(con: sqlite3.Connection, status: Optional[str] = None) -> List[Dict[str, Any]]:
    """Genres that are really in the list, most common first."""
    rows = con.execute(
        "SELECT l.name, count(*) AS n FROM labels l JOIN titles t ON t.id = l.title_id "
        "WHERE l.type = 'genre' AND (? IS NULL OR t.status = ?) GROUP BY l.name ORDER BY n DESC, l.name",
        (status, status),
    )
    return [{"name": row["name"], "count": row["n"]} for row in rows]


def rating_queue(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Watched titles without a rating. Skipped ones go to the back of the queue."""
    rows = con.execute(
        "SELECT * FROM titles WHERE status = 'watched' AND rating IS NULL "
        "ORDER BY rating_skipped_at IS NOT NULL, rating_skipped_at, match_key, year"
    ).fetchall()
    return describe(con, rows)


# Writing


def find_existing(
    con: sqlite3.Connection, kind: str, title: str, year: Optional[int], ids: Dict[str, str]
) -> Optional[int]:
    """The id of a title that is already the same thing, by identifier first and name second."""
    for scheme, value in ids.items():
        row = con.execute(
            "SELECT title_id FROM external_ids WHERE scheme = ? AND value = ?", (scheme, value)
        ).fetchone()
        if row:
            return int(row["title_id"])
    # A missing year on either side is not enough to call it a different title.
    rows = con.execute(
        "SELECT id FROM titles WHERE match_key = ? AND kind = ? AND (year = ? OR year IS NULL OR ? IS NULL) "
        "ORDER BY year IS NULL",
        (match_key(title), kind, year, year),
    ).fetchall()
    for row in rows:
        known = {
            e["scheme"]: e["value"]
            for e in con.execute("SELECT scheme, value FROM external_ids WHERE title_id = ?", (row["id"],))
        }
        # Two different identifiers on the same site mean two different works with one name.
        if not any(known.get(scheme, value) != value for scheme, value in ids.items()):
            return int(row["id"])
    return None


def _set_labels(con: sqlite3.Connection, title_id: int, field: str, names: Sequence[Named]) -> None:
    kind = LABEL_FIELDS[field]
    con.execute("DELETE FROM labels WHERE title_id = ? AND type = ?", (title_id, kind))
    con.executemany(
        "INSERT OR IGNORE INTO labels (title_id, type, name, position, ref) VALUES (?, ?, ?, ?, ?)",
        [(title_id, kind, name, position, ref) for position, (name, ref) in enumerate(names)],
    )


def _record_source(con: sqlite3.Connection, title_id: int, field: str, fact: Fact) -> None:
    con.execute(
        "INSERT OR REPLACE INTO provenance (title_id, field, source, url, credit, fetched_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (title_id, field, fact.source, clean_link(fact.url) or "", clean_line(fact.credit), now()),
    )


BY_YOU = Fact(None, SOURCE_YOU)


def _set_ids(con: sqlite3.Connection, title_id: int, ids: Dict[str, str]) -> None:
    for scheme, value in ids.items():
        taken = con.execute(
            "SELECT title_id FROM external_ids WHERE scheme = ? AND value = ?", (scheme, value)
        ).fetchone()
        if not taken:
            con.execute("DELETE FROM external_ids WHERE title_id = ? AND scheme = ?", (title_id, scheme))
            con.execute(
                "INSERT INTO external_ids (scheme, value, title_id) VALUES (?, ?, ?)", (scheme, value, title_id)
            )


def _store_field(con: sqlite3.Connection, title_id: int, field: str, value: Any) -> None:
    if field in LABEL_FIELDS:
        _set_labels(con, title_id, field, value)
    else:
        con.execute("UPDATE titles SET {} = ? WHERE id = ?".format(field), (value, title_id))
        if field == "title":
            con.execute("UPDATE titles SET match_key = ? WHERE id = ?", (match_key(value), title_id))


# Fields the owner can type in that a source may also provide.
_DETAIL_FIELDS = {
    "title", "original_title", "year", "documentary", "runtime", "overview", *LABEL_FIELDS,
}  # fmt: skip


def add_title(
    con: sqlite3.Connection,
    fields: Dict[str, Any],
    ids: Optional[Dict[str, str]] = None,
    details: Optional[Details] = None,
    added_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Add one title. A title that is already there is reported, never added twice."""
    ids = dict(ids or {})
    clean = check_fields(fields)
    if details:
        ids.update({k: v for k, v in details.ids.items() if k not in ids})
        clean.setdefault("kind", details.kind)
        for name in ("title", "year"):
            if clean.get(name) in (None, "") and name in details.facts:
                clean[name] = check_fields({name: details.facts[name].value})[name]
    if not clean.get("title"):
        raise Invalid("The title is empty.")
    kind = clean.get("kind") or "film"
    existing = find_existing(con, kind, clean["title"], clean.get("year"), ids)
    if existing:
        entry = get_title(con, existing)
        raise Duplicate(
            "{} is already in the list ({}).".format(name_of(entry), STATUS_NAMES[entry["status"]].lower()), entry
        )

    status = clean.get("status") or ("watched" if clean.get("rating") or clean.get("watched_on") else "want_to_watch")
    if status == "want_to_watch" and (clean.get("rating") or clean.get("watched_on")):
        raise Invalid("A title you have not watched yet cannot have a rating or a watched date.")
    if status == "watching" and kind == "film":
        raise Invalid("Only a series can be “watching”.")
    stamp = now()
    cursor = con.execute(
        "INSERT INTO titles (kind, title, year, match_key, status, rating, watched_on, note, link, "
        "added_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            kind,
            clean["title"],
            clean.get("year"),
            match_key(clean["title"]),
            status,
            clean.get("rating"),
            clean.get("watched_on"),
            clean.get("note", ""),
            clean.get("link", ""),
            added_at or stamp,
            stamp,
        ),
    )
    title_id = int(cursor.lastrowid or 0)
    _set_ids(con, title_id, ids)
    # What the owner typed in is marked as theirs first, so the source cannot replace it.
    for field in sorted(_DETAIL_FIELDS & set(fields)):
        if clean[field] not in (None, "", []):
            _store_field(con, title_id, field, clean[field])
            _record_source(con, title_id, field, BY_YOU)
    if details:
        apply_details(con, title_id, details)
    return get_title(con, title_id)


def apply_details(con: sqlite3.Connection, title_id: int, details: Details) -> None:
    """Fill in what a source knows. Anything the owner typed in stays as it is."""
    protected = {
        row["field"]
        for row in con.execute("SELECT field FROM provenance WHERE title_id = ? AND source = ?", (title_id, SOURCE_YOU))
    }
    _set_ids(con, title_id, details.ids)
    for field, fact in details.facts.items():
        if field in protected or fact.value in (None, "", []):
            continue
        if field == "episodes":
            _store_episodes(con, title_id, fact.value)
        elif field == "poster":
            poster = clean_link(fact.value)
            if not poster or not poster.startswith("https://"):
                continue
            _store_field(con, title_id, field, poster)
        elif field == "ended":
            _store_field(con, title_id, field, 1 if fact.value else 0)
        else:
            try:
                value = check_fields({field: fact.value})[field]
            except Invalid:
                continue
            _store_field(con, title_id, field, value)
        _record_source(con, title_id, field, fact)
    # Without a date the title stays on the list of those that still need their details.
    con.execute("UPDATE titles SET refreshed_at = ? WHERE id = ?", (now() if details.complete else None, title_id))


def _store_episodes(con: sqlite3.Connection, title_id: int, episodes: Sequence[Episode]) -> None:
    con.execute("DELETE FROM episodes WHERE title_id = ?", (title_id,))
    con.executemany(
        "INSERT OR IGNORE INTO episodes (title_id, season, number, name, runtime, aired_on) VALUES (?, ?, ?, ?, ?, ?)",
        [
            (title_id, e.season, e.number, clean_line(e.name), e.runtime, parse_date(e.aired_on))
            for e in list(episodes)[:MAX_EPISODES]
        ],
    )


def set_seasons(con: sqlite3.Connection, title_id: int, sizes: Sequence[Any]) -> Dict[str, Any]:
    """Describe a series by hand: how many episodes each season has, starting from season 1."""
    entry = get_title(con, title_id)
    if entry["type"] != "series":
        raise Invalid("Only a series has episodes.")
    numbers = [_in_range(size, 1, 500, "Each season has from 1 to 500 episodes.") for size in sizes]
    if not numbers or len(numbers) > 100 or None in numbers:
        raise Invalid("Give the number of episodes in each season, for example 8, 10, 10.")
    _store_episodes(
        con,
        title_id,
        [Episode(s, n) for s, size in enumerate(numbers, 1) for n in range(1, (size or 0) + 1)],
    )
    _record_source(con, title_id, "episodes", BY_YOU)
    _touch(con, title_id)
    return get_details(con, title_id)


def _touch(con: sqlite3.Connection, title_id: int) -> None:
    con.execute("UPDATE titles SET updated_at = ? WHERE id = ?", (now(), title_id))


def update_title(con: sqlite3.Connection, title_id: int, changes: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Change what the owner controls. Returns the title and a plain list of what changed."""
    before = get_title(con, title_id)
    clean = check_fields(changes)
    if not clean:
        raise Invalid("Nothing to change.")
    kind = clean.pop("kind", before["type"])
    if kind != before["type"]:
        if kind == "film" and (before["progress"] or {}).get("seen"):
            raise Invalid("This series has episodes ticked, so it cannot become a film.")
        con.execute("UPDATE titles SET kind = ? WHERE id = ?", (kind, title_id))

    if "status" not in clean and before["status"] == "want_to_watch":
        # Nobody rates or dates something they have not seen.
        if clean.get("rating") or clean.get("watched_on"):
            clean["status"] = "watched"
    status = clean.get("status", before["status"])
    if status == "watching" and kind == "film":
        raise Invalid("Only a series can be “watching”.")

    for field, value in clean.items():
        _store_field(con, title_id, field, value)
        if field in _DETAIL_FIELDS:
            if value in (None, "", []):
                con.execute("DELETE FROM provenance WHERE title_id = ? AND field = ?", (title_id, field))
            else:
                _record_source(con, title_id, field, BY_YOU)
    if "rating" in clean or "status" in clean:
        con.execute("UPDATE titles SET rating_skipped_at = NULL WHERE id = ?", (title_id,))
    _touch(con, title_id)
    after = get_title(con, title_id)
    return after, _what_changed(before, after)


def _what_changed(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    notes = []
    for field, label in (
        ("status", "status"),
        ("rating", "rating"),
        ("watched_on", "watched date"),
        ("title", "title"),
        ("year", "year"),
        ("type", "type"),
        ("documentary", "documentary"),
        ("runtime", "length"),
        ("link", "link"),
    ):
        if before[field] != after[field]:
            old, new = (
                "none" if v in (None, "") else str(v).lower() if isinstance(v, bool) else v
                for v in (before[field], after[field])
            )
            notes.append("{}: {} -> {}".format(label, old, new))
    if before["note"] != after["note"]:
        notes.append("note saved" if after["note"] else "note cleared")
    for field in ("original_title", "overview", *LABEL_FIELDS):
        if before[field] != after[field]:
            notes.append("{} changed".format(field.replace("_", " ")))
    return notes


def set_seen(
    con: sqlite3.Connection,
    title_id: int,
    season: Optional[int],
    episodes: Optional[Sequence[int]] = None,
    seen: bool = True,
    through: bool = False,
) -> Tuple[Dict[str, Any], List[str]]:
    """Tick or untick episodes: some of a season, a whole season, or everything up to a point.

    With no episode numbers the whole season is meant, limited to what has aired.
    With `through`, every earlier episode is included as well.
    """
    before = get_title(con, title_id)
    if before["type"] != "series":
        raise Invalid("{} is a film, so it has no episodes.".format(name_of(before)))
    rows = con.execute(
        "SELECT season, number, aired_on FROM episodes WHERE title_id = ? ORDER BY season, number", (title_id,)
    ).fetchall()
    known = {(row["season"], row["number"]) for row in rows}
    if season is None:
        raise Invalid("Say which season.")
    season = _whole_number(season)
    if season is None or not 0 <= season <= 200:
        raise Invalid("The season must be a number.")
    numbers = None if episodes is None else [_whole_number(n) for n in episodes]
    if numbers is not None and (not numbers or any(n is None or not 0 <= n <= 5000 for n in numbers)):
        raise Invalid("Episode numbers must be whole numbers.")

    today = dt.date.today().isoformat()
    if numbers is None:
        if not any(s == season for s, _ in known):
            if not known:
                raise Invalid("The episode list of {} is not known. Give the episode numbers.".format(name_of(before)))
            raise Invalid("{} has no season {}.".format(name_of(before), season))
        targets = {
            (row["season"], row["number"])
            for row in rows
            if row["season"] == season and (not seen or not row["aired_on"] or row["aired_on"] <= today)
        }
        if not targets:
            raise Invalid("Season {} has not started yet.".format(season))
    else:
        targets = {(season, int(n)) for n in numbers if n is not None}
        missing = sorted(targets - known) if known else []
        if missing and seen:
            raise Invalid(
                "{} has no episode {}.".format(
                    name_of(before), ", ".join("S{}E{}".format(s, n) for s, n in missing[:5])
                )
            )
    if through:
        last = max(targets)
        targets |= {key for key in known if key[0] > 0 and key <= last}

    already = {
        (row["season"], row["number"])
        for row in con.execute("SELECT season, number FROM seen_episodes WHERE title_id = ?", (title_id,))
    }
    targets = targets - already if seen else targets & already
    if seen:
        con.executemany(
            "INSERT OR IGNORE INTO seen_episodes (title_id, season, number, seen_at) VALUES (?, ?, ?, ?)",
            [(title_id, s, n, now()) for s, n in sorted(targets)],
        )
    else:
        con.executemany(
            "DELETE FROM seen_episodes WHERE title_id = ? AND season = ? AND number = ?",
            [(title_id, s, n) for s, n in targets],
        )

    after = get_title(con, title_id)
    track = after["progress"] or {}
    caught_up = bool(track.get("aired")) and track["seen"] >= track["aired"]
    finished = caught_up and track["seen"] >= track["total"] and after["ended"] is not False
    status = after["status"]
    if seen and finished:
        status = "watched"
    elif seen and status in ("want_to_watch", "dropped"):
        status = "watching"
    elif not seen and status == "watched" and before["progress"] and not before["progress"]["next"]:
        status = "watching"
    con.execute("UPDATE titles SET status = ? WHERE id = ?", (status, title_id))
    _touch(con, title_id)
    after = get_title(con, title_id)
    notes = ["{} {}".format(plural(len(targets), "episode"), "ticked" if seen else "unticked")]
    return after, notes + _what_changed(before, after)


def skip_rating(con: sqlite3.Connection, title_id: int) -> None:
    get_title(con, title_id)
    con.execute("UPDATE titles SET rating_skipped_at = ? WHERE id = ?", (now(), title_id))


# Removing, with a way back

_SNAPSHOT_TABLES = ("external_ids", "labels", "provenance", "episodes", "seen_episodes")


def snapshot(con: sqlite3.Connection, title_id: int) -> Dict[str, Any]:
    row = con.execute("SELECT * FROM titles WHERE id = ?", (title_id,)).fetchone()
    data: Dict[str, Any] = {"titles": [dict(row)]}
    for table in _SNAPSHOT_TABLES:
        data[table] = [dict(r) for r in con.execute("SELECT * FROM {} WHERE title_id = ?".format(table), (title_id,))]
    return data


def remove_title(con: sqlite3.Connection, title_id: int) -> Dict[str, Any]:
    entry = get_title(con, title_id)
    con.execute(
        "INSERT OR REPLACE INTO removed (id, removed_at, data) VALUES (?, ?, ?)",
        (title_id, now(), json.dumps(snapshot(con, title_id), ensure_ascii=False)),
    )
    con.execute("DELETE FROM titles WHERE id = ?", (title_id,))
    return entry


def removed_titles(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    result = []
    for row in con.execute("SELECT id, removed_at, data FROM removed ORDER BY removed_at DESC, id DESC"):
        title = json.loads(row["data"])["titles"][0]
        result.append(
            {
                "id": row["id"],
                "title": title["title"],
                "year": title["year"],
                "type": title["kind"],
                "removed_at": row["removed_at"],
            }
        )
    return result


def bring_back(con: sqlite3.Connection, title_id: int) -> Dict[str, Any]:
    row = con.execute("SELECT data FROM removed WHERE id = ?", (title_id,)).fetchone()
    if not row:
        raise NotFound("That title is no longer available to bring back.")
    data = json.loads(row["data"])
    title = data["titles"][0]
    ids = {e["scheme"]: e["value"] for e in data["external_ids"]}
    existing = find_existing(con, title["kind"], title["title"], title["year"], ids)
    if existing:
        entry = get_title(con, existing)
        raise Duplicate("{} has been added again since.".format(name_of(entry)), entry)
    for table in ("titles",) + _SNAPSHOT_TABLES:
        current = {column["name"] for column in con.execute("PRAGMA table_info({})".format(table))}
        for record in data[table]:
            columns = [name for name in record if name in current]
            con.execute(
                "INSERT INTO {} ({}) VALUES ({})".format(table, ", ".join(columns), ", ".join("?" * len(columns))),
                [record[c] for c in columns],
            )
    con.execute("DELETE FROM removed WHERE id = ?", (title_id,))
    return get_title(con, title_id)


def forget_old_removals(con: sqlite3.Connection) -> None:
    limit = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_REMOVED_DAYS)
    con.execute("DELETE FROM removed WHERE removed_at < ?", (limit.strftime("%Y-%m-%dT%H:%M:%SZ"),))


def name_of(entry: Dict[str, Any]) -> str:
    return "{} ({})".format(entry["title"], entry["year"]) if entry.get("year") else str(entry["title"])
