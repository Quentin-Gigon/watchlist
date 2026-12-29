"""Watchlist itself: the list, the film database and the work in the background.

The web pages, the MCP tools and the command line all use one of these. Requests to other
services always happen outside a database transaction, so a slow answer never blocks
the list.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
import sys
import threading
import time
import traceback
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import imports, library, taste
from .config import Config
from .db import Database, get_setting, now, set_setting
from .library import Duplicate, Invalid, NotFound, find_existing, get_title, name_of
from .posters import Posters
from .sources import Candidate, Details, Seed, Source, SourceError
from .text import clean_line, clean_link, parse_reference

ID_PATTERNS = {
    "wikidata": r"Q[1-9]\d{0,11}",
    "tvmaze": r"\d{1,10}",
    "imdb": r"tt\d{7,10}",
    "tmdb_film": r"\d{1,10}",
    "tmdb_series": r"\d{1,10}",
    "letterboxd": r"[a-z0-9-]{1,200}",
}
# From this rating on, a director is worth looking up for something new.
HIGH_RATING = 8
MAX_SEEDS = 6
DETAILS_BATCH = 10
REFRESH_PER_DAY = 60
DEMO_LIMITS = "The example knows only a few titles. Without --demo, Watchlist searches Wikidata and TVmaze."


def check_ids(ids: Any) -> Dict[str, str]:
    """Identifiers from outside, limited to the kinds we know."""
    if ids in (None, ""):
        return {}
    if not isinstance(ids, dict):
        raise Invalid('The identifiers must be an object such as {"imdb": "tt0047478"}.')
    clean = {}
    for scheme, value in ids.items():
        pattern = ID_PATTERNS.get(scheme)
        if not pattern or not re.fullmatch(pattern, str(value)):
            raise Invalid("Unknown identifier: {}.".format(clean_line("{} {}".format(scheme, value), 80)))
        clean[scheme] = str(value)
    return clean


class App:
    def __init__(self, config: Config, source: Source, stop: Optional[threading.Event] = None):
        self.config = config
        self.source = source
        self.stop = stop or threading.Event()
        self.db = Database(config.database, config.backups)
        self.posters = Posters(source, config.cache / "posters")
        self.worker = Worker(self)

    def open(self) -> None:
        self.db.prepare()

    def close(self) -> None:
        """Stop the background work and let go of every file."""
        self.stop.set()
        self.worker.wake.set()
        if self.worker.is_alive():
            self.worker.join(5)
        self.source.close()

    # Looking things up

    def search(self, text: Any, kind: Optional[str] = None, limit: int = 8) -> Dict[str, Any]:
        """Titles in the film database, with a mark on those already in the list."""
        text = clean_line(text, 2000)
        if not text:
            raise Invalid("Type a title or paste a link.")
        if kind not in (None, "") and kind not in library.KINDS:
            raise Invalid("The type must be film or series.")
        reference = parse_reference(text)
        if reference:
            found = self.source.lookup([reference]).get(reference)
            candidates, problems = ([found] if found else []), []
            if not found:
                problems = ["That link is not in the film database. You can still add the title by hand."]
        elif clean_link(text) or "://" in text:
            candidates, problems = [], ["That is not a link Watchlist can look up. Type the title instead."]
        else:
            answer = self.source.search(text[:200], kind or None, limit)
            candidates, problems = answer.candidates, answer.problems
        if self.config.demo and not candidates and (reference or not problems):
            problems = [DEMO_LIMITS]
        with self.db.read() as con:
            results = [self._as_result(con, candidate) for candidate in candidates]
        return {"results": results, "problems": problems, "is_link": bool(reference)}

    @staticmethod
    def _as_result(con: sqlite3.Connection, candidate: Candidate) -> Dict[str, Any]:
        result = candidate.as_dict()
        existing = find_existing(con, candidate.kind, candidate.title, candidate.year, candidate.ids)
        entry = get_title(con, existing) if existing else None
        result["in_list"] = {"id": entry["id"], "status": entry["status"], "rating": entry["rating"]} if entry else None
        return result

    # Adding and changing

    def add(self, data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        """Add a title from the film database, from a link, or by hand."""
        fields = dict(data)
        ids = check_ids(fields.pop("ids", None))
        notes: List[str] = []
        reference = parse_reference(fields.get("link")) if not ids else None
        details: Optional[Details] = None
        if reference:
            candidate = self.source.lookup([reference]).get(reference)
            if candidate:
                ids = candidate.ids
                details = imports.from_candidate(candidate)
                fields.pop("link")
                fields["type"] = candidate.kind
            elif not clean_line(fields.get("title")):
                raise NotFound("That link is not in the film database. Give a title to add it by hand.")
        if ids:
            kind = fields.get("type") or (details.kind if details else "film")
            if kind not in library.KINDS:
                raise Invalid("The type must be film or series.")
            with self.db.read() as con:
                self._refuse_duplicate(con, kind, fields, ids, details)
            try:
                details = self.source.details(kind, ids) or details
            except SourceError as error:
                notes.append("{} The details will follow.".format(error))
            if not details:
                if not clean_line(fields.get("title")):
                    raise NotFound("That title is not in the film database.")
                details = Details(kind, dict(ids), {}, complete=not notes)
            # Name and year come from the source here. They were only sent along as a fallback.
            for name in ("title", "year"):
                if name in details.facts:
                    fields.pop(name, None)
            if details.kind != kind:
                fields["type"] = details.kind
        with self.db.write() as con:
            entry = library.add_title(con, fields, ids, details)
        self.worker.wake.set()
        return entry, notes

    @staticmethod
    def _refuse_duplicate(
        con: sqlite3.Connection, kind: str, fields: Dict[str, Any], ids: Dict[str, str], details: Optional[Details]
    ) -> None:
        """Say so before asking the film database for anything."""
        facts = details.facts if details else {}
        title = facts["title"].value if "title" in facts else clean_line(fields.get("title"))
        year = facts["year"].value if "year" in facts else fields.get("year")
        existing = find_existing(con, kind, title, year if isinstance(year, int) else None, ids) if title else None
        if existing:
            entry = get_title(con, existing)
            raise Duplicate(
                "{} is already in the list ({}).".format(name_of(entry), library.STATUS_NAMES[entry["status"]].lower()),
                entry,
            )

    def refresh(self, title_id: int) -> Dict[str, Any]:
        """Fetch the details of one title again."""
        with self.db.read() as con:
            entry = get_title(con, title_id)
        if not entry["ids"]:
            raise Invalid("This title was added by hand, so there is nothing to fetch.")
        details = self.source.details(entry["type"], entry["ids"])
        if not details:
            raise NotFound("The film database has no details for this title.")
        with self.db.write() as con:
            library.apply_details(con, title_id, details)
            return library.get_details(con, title_id)

    def identify(self, title_id: int, ids: Any = None, link: Any = None, kind: Optional[str] = None) -> Dict[str, Any]:
        """Connect a title that was added by hand to the film database."""
        clean = check_ids(ids)
        with self.db.read() as con:
            entry = get_title(con, title_id)
        if not clean:
            reference = parse_reference(link)
            if not reference:
                raise Invalid("Paste a link from IMDb, TMDB, Letterboxd, Wikidata or TVmaze.")
            candidate = self.source.lookup([reference]).get(reference)
            if not candidate:
                raise NotFound("That link is not in the film database.")
            clean, kind = candidate.ids, candidate.kind
        kind = kind or entry["type"]
        with self.db.read() as con:
            self._check_free(con, title_id, clean)
        details = self.source.details(kind, clean)
        if not details:
            raise NotFound("The film database has no details for this title.")
        with self.db.write() as con:
            self._check_free(con, title_id, details.ids)
            if details.kind != entry["type"]:
                library.update_title(con, title_id, {"type": details.kind})
            library.apply_details(con, title_id, details)
            return library.get_details(con, title_id)

    @staticmethod
    def _check_free(con: sqlite3.Connection, title_id: int, ids: Dict[str, str]) -> None:
        for scheme, value in ids.items():
            row = con.execute(
                "SELECT title_id FROM external_ids WHERE scheme = ? AND value = ?", (scheme, value)
            ).fetchone()
            if row and row["title_id"] != title_id:
                other = get_title(con, row["title_id"])
                raise Duplicate("{} is already in the list.".format(name_of(other)), other)

    # Something new

    def discover(self, limit: int = 6, exclude: Sequence[str] = ()) -> Dict[str, Any]:
        """Films by directors the owner rates highly, without anything already in the list."""
        with self.db.read() as con:
            seeds = self._seeds(con)
            rated = con.execute("SELECT count(*) FROM titles WHERE rating IS NOT NULL").fetchone()[0]
        if not seeds:
            note = (
                "Rate a few films you love, and films by the same directors will appear here."
                if not rated
                else "No film with a known director has {} or more yet. Rate a few favourites first.".format(
                    HIGH_RATING
                )
            )
            return {"suggestions": [], "notes": [note]}
        suggestions = []
        found = self.source.by_directors(seeds, 48)
        with self.db.read() as con:
            for suggestion in found:
                candidate, seed = suggestion.candidate, suggestion.seed
                if candidate.ids.get("wikidata") in exclude or (candidate.year or 0) > dt.date.today().year:
                    continue
                if find_existing(con, candidate.kind, candidate.title, candidate.year, candidate.ids):
                    continue
                result = candidate.as_dict()
                result["reason"] = "By {}. You gave {} {}.".format(seed.name, seed.title, seed.rating)
                suggestions.append(result)
        notes = (
            []
            if suggestions
            else ["Nothing new by the directors you rate highly. Rating more films widens the search."]
        )
        return {"suggestions": suggestions[:limit], "remaining": max(0, len(suggestions) - limit), "notes": notes}

    def _seeds(self, con: sqlite3.Connection) -> List[Seed]:
        rows = con.execute(
            "SELECT l.name, l.ref, t.title, t.rating, t.year FROM titles t JOIN labels l ON l.title_id = t.id "
            "WHERE l.type = 'director' AND l.ref != '' AND t.kind = 'film' AND t.rating >= ? "
            "ORDER BY t.rating DESC, t.year DESC",
            (HIGH_RATING,),
        ).fetchall()
        best: Dict[str, Seed] = {}
        for row in rows:
            best.setdefault(row["ref"], Seed(row["name"], row["ref"], row["title"], row["rating"]))
        # The best rated always count. Among equals the choice changes from day to day.
        day = dt.date.today().isoformat()

        def order(seed: Seed) -> Tuple[int, str]:
            return (-seed.rating, hashlib.sha256((day + seed.ref).encode()).hexdigest())

        return sorted(best.values(), key=order)[:MAX_SEEDS]

    # State for the pages

    def pending_details(self, con: sqlite3.Connection) -> int:
        return int(
            con.execute(
                "SELECT count(*) FROM titles t WHERE refreshed_at IS NULL "
                "AND EXISTS (SELECT 1 FROM external_ids e WHERE e.title_id = t.id)"
            ).fetchone()[0]
        )


class Worker(threading.Thread):
    """Everything that can happen without anyone waiting for it."""

    def __init__(self, app: App):
        super().__init__(name="watchlist-worker", daemon=True)
        self.app = app
        self.wake = threading.Event()
        self.problem = ""
        self._quiet_until = 0.0
        self._failures = 0

    def run(self) -> None:
        while not self.app.stop.is_set():
            busy = False
            if time.monotonic() >= self._quiet_until:
                try:
                    busy = self.step()
                    self.problem, self._failures = "", 0
                except SourceError as error:
                    self.problem = str(error)
                    self._failures += 1
                    self._quiet_until = time.monotonic() + min(1800, 15 * 2**self._failures)
                except Exception:  # noqa: BLE001 - one bad title must not stop the backups
                    traceback.print_exc(file=sys.stderr)
                    self._failures += 1
                    self._quiet_until = time.monotonic() + 300
            if not busy:
                self.wake.wait(timeout=20)
                self.wake.clear()

    def step(self) -> bool:
        """One piece of work. False when there is nothing to do right now."""
        self.daily()
        if imports.match_some(self.app.db, self.app.source):
            return True
        return self.complete_details() or self.refresh_old()

    def daily(self) -> None:
        """Backup and tidying, once a day."""
        app = self.app
        today = dt.date.today().isoformat()
        with app.db.read() as con:
            if get_setting(con, "last_daily") == today:
                return
        if not app.config.demo:
            app.db.daily_backup()
        app.source.tidy()
        with app.db.write() as con:
            library.forget_old_removals(con)
            imports.forget_old(con)
            con.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
            set_setting(con, "last_daily", today)

    def complete_details(self) -> bool:
        """Fetch what is still missing for titles that were just added or imported."""
        with self.app.db.read() as con:
            rows = con.execute(
                "SELECT id FROM titles t WHERE refreshed_at IS NULL "
                "AND EXISTS (SELECT 1 FROM external_ids e WHERE e.title_id = t.id) ORDER BY id DESC LIMIT ?",
                (DETAILS_BATCH,),
            ).fetchall()
        return self._fetch([row["id"] for row in rows])

    def refresh_old(self) -> bool:
        """Look again at running series every week, at unfinished entries every month, at the rest twice a year."""
        if self.app.config.demo:
            return False
        today = dt.date.today()

        def before(days: int) -> str:
            return "{}T00:00:00Z".format((today - dt.timedelta(days=days)).isoformat())

        with self.app.db.read() as con:
            day, _, count = get_setting(con, "refreshed_today").partition(" ")
            done = int(count or 0) if day == today.isoformat() else 0
            rows = con.execute(
                "SELECT id FROM titles t WHERE refreshed_at IS NOT NULL "
                "AND EXISTS (SELECT 1 FROM external_ids e WHERE e.title_id = t.id) AND ("
                "refreshed_at < ? OR (refreshed_at < ? AND (runtime IS NULL OR year IS NULL OR year >= ?)) "
                "OR (refreshed_at < ? AND kind = 'series' AND ended IS NOT 1)) ORDER BY refreshed_at LIMIT ?",
                (
                    before(150 if self.app.config.tmdb_read_access_token else 180),
                    before(30),
                    today.year,
                    before(7),
                    DETAILS_BATCH,
                ),
            ).fetchall()
        if not rows or done >= REFRESH_PER_DAY:
            return False
        with self.app.db.write() as con:
            set_setting(con, "refreshed_today", "{} {}".format(today.isoformat(), done + len(rows)))
        return self._fetch([row["id"] for row in rows])

    def _fetch(self, title_ids: Sequence[int]) -> bool:
        if not title_ids:
            return False
        with self.app.db.read() as con:
            entries = [get_title(con, title_id) for title_id in title_ids]
        found = self.app.source.details_many([(entry["type"], entry["ids"]) for entry in entries])
        for entry, details in zip(entries, found):
            with self.app.db.write() as con:
                if not con.execute("SELECT 1 FROM titles WHERE id = ?", (entry["id"],)).fetchone():
                    continue
                if details:
                    library.apply_details(con, entry["id"], details)
                else:
                    # The source does not have it. Mark it, or it would be asked for forever.
                    con.execute("UPDATE titles SET refreshed_at = ? WHERE id = ?", (now(), entry["id"]))
            poster = details.facts.get("poster") if details else None
            if poster:
                self.app.posters.get(str(poster.value), small=True)
        return True


def references_of(entry: Dict[str, Any]) -> List[Dict[str, str]]:
    """Links to the same title elsewhere, for the details page."""
    ids = entry["ids"]
    addresses = (
        ("IMDb", "imdb", "https://www.imdb.com/title/{}/"),
        ("TMDB", "tmdb_film", "https://www.themoviedb.org/movie/{}"),
        ("TMDB", "tmdb_series", "https://www.themoviedb.org/tv/{}"),
        ("Letterboxd", "letterboxd", "https://letterboxd.com/film/{}/"),
        ("TVmaze", "tvmaze", "https://www.tvmaze.com/shows/{}"),
        ("Wikidata", "wikidata", "https://www.wikidata.org/wiki/{}"),
    )
    return [
        {"label": label, "url": address.format(ids[scheme])}
        for label, scheme, address in addresses
        if scheme in ids and re.fullmatch(ID_PATTERNS[scheme], ids[scheme])
    ]


def tonight(app: App, **wishes: Any) -> Dict[str, Any]:
    with app.db.read() as con:
        return taste.tonight(con, **wishes)
