"""What the pages can ask for, as JSON. The rules live in library.py and app.py."""

from __future__ import annotations

import json
import re
import sqlite3
import zlib
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple
from urllib.parse import unquote

from . import REPOSITORY, __version__, backup, importers, imports, library, posters, taste
from .app import App, references_of, tonight
from .db import now
from .library import Invalid, NotFound
from .sources import ORIGINS
from .text import parse_json, whole_number

MAX_JSON = 1024 * 1024
YEAR = 365 * 24 * 3600
# How many colours there are for title cards. The colours themselves are in static/style.css.
TINTS = 12


class Request(NamedTuple):
    """What a handler gets to see."""

    app: App
    params: Dict[str, str]
    query: Dict[str, str]
    body: bytes
    headers: Dict[str, str]

    def json(self) -> Dict[str, Any]:
        if not self.body:
            return {}
        try:
            data = parse_json(self.body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise Invalid("The request is not valid JSON.") from None
        if not isinstance(data, dict):
            raise Invalid("The request must be a JSON object.")
        return data


class Response(NamedTuple):
    status: int = 200
    body: bytes = b""
    type: str = "application/json; charset=utf-8"
    headers: Tuple[Tuple[str, str], ...] = (("Cache-Control", "no-store"),)


def as_json(data: Any, status: int = 200, headers: Tuple[Tuple[str, str], ...] = ()) -> Response:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(status, body, headers=(("Cache-Control", "no-store"), *headers))


# Reading what was asked


def _number(text: Optional[str], name: str) -> Optional[int]:
    if text in (None, ""):
        return None
    if not re.fullmatch(r"\d{1,9}", str(text)):
        raise Invalid("{} must be a whole number.".format(name))
    return int(str(text))


def _yes_no(text: Optional[str]) -> Optional[bool]:
    return {"1": True, "true": True, "0": False, "false": False}.get(text or "")


def _title_id(request: Request) -> int:
    number = _number(request.params["id"], "The title number")
    if number is None:
        raise NotFound("There is no such title.")
    return number


def _shown(con: sqlite3.Connection, entries: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Entries as the pages get them: the poster has an address inside the app, and the title card a colour."""
    first_titles = library.first_titles(con)
    result = []
    for entry in entries:
        entry = dict(entry, tint=_tint(entry, first_titles))
        if "id" in entry:
            address = entry.pop("poster", "")
            entry["poster"] = "/posters/{}?v={}".format(entry["id"], posters.tag(address)) if address else ""
        result.append(entry)
    return result


def _tint(entry: Dict[str, Any], first_titles: Dict[str, int]) -> int:
    """One colour per director. It follows the number of their first title, so neighbours in the list differ."""
    people = entry["directors"] or entry.get("creators") or []
    if people and people[0] in first_titles:
        return first_titles[people[0]] % TINTS
    if "id" in entry:
        return int(entry["id"]) % TINTS
    return zlib.crc32((people[0] if people else entry["title"]).encode("utf-8")) % TINTS


def _with_details(con: sqlite3.Connection, entry: Dict[str, Any]) -> Dict[str, Any]:
    entry = _shown(con, [entry])[0]
    entry["elsewhere"] = references_of(entry)
    for source in entry["sources"]:
        origin = ORIGINS.get(source["source"])
        source["label"] = origin.label if origin else source["source"]
        source["licence"] = origin.licence if origin else ""
        source["licence_url"] = origin.licence_url if origin else ""
    return entry


# The list


def state(request: Request) -> Dict[str, Any]:
    app = request.app
    with app.db.read() as con:
        return {
            "version": __version__,
            "repository": REPOSITORY,
            "demo": app.config.demo,
            "password": app.config.has_password,
            "counts": library.counts(con),
            "genres": library.genres(con),
            "genres_to_watch": library.genres(con, "want_to_watch"),
            "pending": app.pending_details(con),
            "problem": app.worker.problem,
            "import": imports.current(con),
            "backup": backup.newest_backup(app.db),
        }


def titles(request: Request) -> Dict[str, Any]:
    query = request.query
    filters: Dict[str, Any] = {
        name: query.get(name) or None for name in ("status", "type", "genre", "country", "director", "text", "sort")
    }
    filters.update(
        documentary=_yes_no(query.get("documentary")),
        rated=_yes_no(query.get("rated")),
        min_rating=_number(query.get("min_rating"), "The rating"),
        max_minutes=_number(query.get("max_minutes"), "The length"),
        limit=_number(query.get("limit"), "The page size") or 500,
        offset=_number(query.get("offset"), "The offset") or 0,
    )
    with request.app.db.read() as con:
        found = library.find_titles(con, filters)
        found["titles"] = _shown(con, found["titles"])
    return found


def add(request: Request) -> Response:
    entry, notes = request.app.add(request.json())
    with request.app.db.read() as con:
        return as_json({"title": _shown(con, [entry])[0], "notes": notes}, 201)


def title(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        return _with_details(con, library.get_details(con, _title_id(request)))


def change(request: Request) -> Dict[str, Any]:
    with request.app.db.write() as con:
        library.update_title(con, _title_id(request), request.json())
        return _with_details(con, library.get_details(con, _title_id(request)))


def remove(request: Request) -> Dict[str, Any]:
    with request.app.db.write() as con:
        entry = library.remove_title(con, _title_id(request))
    return {"removed": {"id": entry["id"], "title": entry["title"]}}


def removed(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        return {"titles": library.removed_titles(con), "days": library.KEEP_REMOVED_DAYS}


def bring_back(request: Request) -> Dict[str, Any]:
    with request.app.db.write() as con:
        return _shown(con, [library.bring_back(con, _title_id(request))])[0]


def episodes(request: Request) -> Dict[str, Any]:
    data = request.json()
    numbers = data.get("episodes")
    if numbers is not None and not isinstance(numbers, list):
        raise Invalid("The episodes must be a list of numbers.")
    with request.app.db.write() as con:
        library.set_seen(
            con,
            _title_id(request),
            data.get("season"),
            numbers,
            data.get("seen", True) is not False,
            data.get("through") is True,
        )
        return _with_details(con, library.get_details(con, _title_id(request)))


def seasons(request: Request) -> Dict[str, Any]:
    sizes = request.json().get("sizes")
    if not isinstance(sizes, list):
        raise Invalid("Give the number of episodes in each season, for example 8, 10, 10.")
    with request.app.db.write() as con:
        return _with_details(con, library.set_seasons(con, _title_id(request), sizes))


def refresh(request: Request) -> Dict[str, Any]:
    entry = request.app.refresh(_title_id(request))
    with request.app.db.read() as con:
        return _with_details(con, entry)


def identify(request: Request) -> Dict[str, Any]:
    data = request.json()
    entry = request.app.identify(_title_id(request), data.get("ids"), data.get("link"), data.get("type"))
    with request.app.db.read() as con:
        return _with_details(con, entry)


# Choosing


def search(request: Request) -> Dict[str, Any]:
    found = request.app.search(request.query.get("q"), request.query.get("type"))
    with request.app.db.read() as con:
        found["results"] = _shown(con, found["results"])
    return found


def tonight_picks(request: Request) -> Dict[str, Any]:
    query = request.query
    numbers = [whole_number(part) for part in query.get("exclude", "").split(",")[:5000]]
    result = tonight(
        request.app,
        minutes=_number(query.get("minutes"), "The time"),
        kind=query.get("type") or None,
        genre=query.get("genre") or None,
        documentary=_yes_no(query.get("documentary")),
        exclude=[number for number in numbers if number is not None],
    )
    with request.app.db.read() as con:
        result["picks"] = _shown(con, result["picks"])
        result["continuing"] = _shown(con, taste.continuing(con))
    return result


def something_new(request: Request) -> Dict[str, Any]:
    exclude = [part for part in request.query.get("exclude", "").split(",") if part][:500]
    found = request.app.discover(4, exclude)
    with request.app.db.read() as con:
        found["suggestions"] = _shown(con, found["suggestions"])
    return found


def queue(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        return {"titles": _shown(con, library.rating_queue(con))}


def skip(request: Request) -> Dict[str, Any]:
    with request.app.db.write() as con:
        library.skip_rating(con, _title_id(request))
    return {"ok": True}


def taste_profile(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        return taste.profile(con)


# Import, export, backup


def start_import(request: Request) -> Response:
    name = unquote(request.headers.get("x-file-name", ""))[:200]
    try:
        parsed = importers.read(name, request.body)
    except importers.ImportProblem as problem:
        raise Invalid(str(problem)) from None
    with request.app.db.write() as con:
        import_id = imports.start(con, parsed)
        result = imports.summary(con, import_id)
    request.app.worker.wake.set()
    return as_json(result, 201)


def import_state(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        result = imports.summary(con, request.params["id"])
    result["problem"] = request.app.worker.problem
    return result


def import_rows(request: Request) -> Dict[str, Any]:
    with request.app.db.read() as con:
        return imports.view(con, request.params["id"])


def choose(request: Request) -> Dict[str, Any]:
    position = _number(request.params["row"], "The row")
    with request.app.db.write() as con:
        imports.choose(con, request.params["id"], position or 0, request.json().get("choice"))
    return {"ok": True}


def save_import(request: Request) -> Dict[str, Any]:
    app = request.app
    with app.db.read() as con:
        imports.summary(con, request.params["id"])
    app.db.safety_copy("before-import")
    with app.db.write() as con:
        result = imports.commit(con, request.params["id"])
    app.worker.wake.set()
    return {"result": result, "message": imports.describe_result(result)}


def cancel_import(request: Request) -> Dict[str, Any]:
    with request.app.db.write() as con:
        imports.discard(con, request.params["id"])
    return {"ok": True}


def _download(name: str, body: bytes, kind: str) -> Response:
    headers = (("Cache-Control", "no-store"), ("Content-Disposition", 'attachment; filename="{}"'.format(name)))
    return Response(200, body, kind, headers)


def export_csv(request: Request) -> Response:
    which = request.params["which"]
    if which not in ("watched", "to-watch"):
        raise NotFound("There is no such export.")
    with request.app.db.read() as con:
        text = backup.letterboxd_csv(con, which == "to-watch")
    return _download("watchlist-{}.csv".format(which), text.encode("utf-8"), "text/csv; charset=utf-8")


def export_backup(request: Request) -> Response:
    with request.app.db.read() as con:
        content = backup.full_backup(con)
    body = json.dumps(content, ensure_ascii=False, indent=1).encode("utf-8")
    return _download("watchlist-backup-{}.json".format(now()[:10]), body, "application/json; charset=utf-8")


def restore(request: Request) -> Dict[str, Any]:
    message = backup.restore(request.app.db, request.body)
    request.app.worker.wake.set()
    return {"message": message}


# Posters


def poster(request: Request) -> Response:
    app = request.app
    with app.db.read() as con:
        address = library.get_title(con, _title_id(request))["poster"]
    picture = app.posters.get(address, small=request.query.get("size") != "large") if address else None
    if not picture:
        raise NotFound("There is no poster.")
    exact = request.query.get("v") == posters.tag(address)
    caching = "private, max-age={}, immutable".format(YEAR) if exact else "private, no-cache"
    return Response(200, picture.data, picture.type, (("Cache-Control", caching),))


Handler = Callable[[Request], Any]
ROUTES: List[Tuple[str, str, Handler, int]] = [
    ("GET", "/api/state", state, 0),
    ("GET", "/api/titles", titles, 0),
    ("POST", "/api/titles", add, MAX_JSON),
    ("GET", "/api/titles/{id}", title, 0),
    ("PATCH", "/api/titles/{id}", change, MAX_JSON),
    ("DELETE", "/api/titles/{id}", remove, 0),
    ("POST", "/api/titles/{id}/episodes", episodes, MAX_JSON),
    ("POST", "/api/titles/{id}/seasons", seasons, MAX_JSON),
    ("POST", "/api/titles/{id}/refresh", refresh, MAX_JSON),
    ("POST", "/api/titles/{id}/identify", identify, MAX_JSON),
    ("POST", "/api/titles/{id}/skip", skip, MAX_JSON),
    ("GET", "/api/removed", removed, 0),
    ("POST", "/api/removed/{id}", bring_back, MAX_JSON),
    ("GET", "/api/search", search, 0),
    ("GET", "/api/tonight", tonight_picks, 0),
    ("GET", "/api/new", something_new, 0),
    ("GET", "/api/queue", queue, 0),
    ("GET", "/api/taste", taste_profile, 0),
    ("POST", "/api/imports", start_import, importers.MAX_UPLOAD),
    ("GET", "/api/imports/{id}", import_state, 0),
    ("GET", "/api/imports/{id}/rows", import_rows, 0),
    ("PATCH", "/api/imports/{id}/rows/{row}", choose, MAX_JSON),
    ("POST", "/api/imports/{id}/save", save_import, MAX_JSON),
    ("DELETE", "/api/imports/{id}", cancel_import, 0),
    ("GET", "/api/export/{which}.csv", export_csv, 0),
    ("GET", "/api/export/backup.json", export_backup, 0),
    ("POST", "/api/restore", restore, backup.MAX_BACKUP),
    ("GET", "/posters/{id}", poster, 0),
]
