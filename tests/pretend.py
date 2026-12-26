"""Pretend versions of Wikidata, Wikipedia, Commons and TVmaze, so no test needs the internet.

They answer in the same shape as the real services, for a handful of invented titles.
"""

from __future__ import annotations

import gzip
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

JPEG = b"\xff\xd8\xff\xe0" + b"picture" * 20
NAMES = {
    "Q11424": "film",
    "Q5398426": "television series",
    "Q93204": "documentary film",
    "Q901": "Ada Linden",
    "Q902": "Bruno Keller",
    "Q903": "Chiara Moss",
    "Q911": "drama film",
    "Q912": "comedy film",
    "Q913": "documentary film",
    "Q921": "Switzerland",
    "Q922": "United States of America",
}


def _value(kind: str, value: Any, rank: str = "normal", qualifiers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    statement = {"rank": rank, "mainsnak": {"snaktype": "value", "datavalue": {"type": kind, "value": value}}}
    if qualifiers:
        statement["qualifiers"] = qualifiers
    return statement


def _film(
    number: str,
    title: str,
    years: List[int],
    directors: List[str],
    minutes: Optional[int] = 100,
    imdb: str = "",
    slug: str = "",
    genres: Tuple[str, ...] = ("Q911",),
    types: Tuple[str, ...] = ("Q11424",),
    article: str = "",
    poster: str = "",
    original: str = "",
    aliases: Tuple[str, ...] = (),
    **more: str,
) -> Dict[str, Any]:
    def items(numbers: Any) -> List[Dict[str, Any]]:
        return [_value("wikibase-entityid", {"id": q}) for q in numbers]

    claims: Dict[str, Any] = {
        "P31": items(types),
        "P57": items(directors),
        "P136": items(genres),
        "P495": items(["Q921"]),
        "P577": [_value("time", {"time": "+{}-05-01T00:00:00Z".format(year), "precision": 11}) for year in years],
    }
    if minutes:
        amount = {"amount": "+{}".format(minutes), "unit": "http://www.wikidata.org/entity/Q7727"}
        claims["P2047"] = [_value("quantity", amount)]
    if original:
        claims["P1476"] = [_value("monolingualtext", {"text": original, "language": "de"})]
    if poster:
        claims["P3383"] = [_value("string", poster)]
    for prop, value in {"P345": imdb, "P6127": slug, **more}.items():
        if value:
            claims[prop] = [_value("string", value)]
    entity: Dict[str, Any] = {
        "id": number,
        "type": "item",
        "labels": {"en": {"language": "en", "value": title}},
        "aliases": {"en": [{"language": "en", "value": alias} for alias in aliases]},
        "descriptions": {"en": {"language": "en", "value": "{} film".format(years[0] if years else "a")}},
        "claims": claims,
        "sitelinks": {"enwiki": {"site": "enwiki", "title": article}} if article else {},
    }
    return entity


FILMS = {
    film["id"]: film
    for film in (
        _film("Q101", "The Paper Harbour", [2004], ["Q901"], 112, "tt9000101", "the-paper-harbour",
              article="The Paper Harbour (film)", poster="Paper Harbour poster.jpg", original="Der Papierhafen"),
        _film("Q102", "Low Tide", [2011], ["Q901"], 95, "tt9000102", "low-tide-2011", genres=("Q912",)),
        _film("Q103", "Low Tide", [1974], ["Q902"], 140, "tt9000103", "low-tide"),
        _film("Q104", "Salt", [2019], ["Q901", "Q903"], None, "tt9000104", "salt-2019"),
        _film("Q105", "Nine Doors Down", [1999], ["Q902"], 88, "tt9000105", "nine-doors-down",
              article="Nine Doors Down", poster="Not free.jpg"),
        _film("Q106", "How Glass Is Made", [2016], ["Q903"], 71, "tt9000106", "how-glass-is-made",
              genres=("Q913",), types=("Q93204",)),
        _film("Q107", "Twins", [2008], ["Q902"], 90, "tt9000107", "twins-2008"),
        _film("Q108", "Twins", [2008], ["Q903"], 91, "tt9000108", "twins-2008-1"),
        _film("Q109", "Hardly Known", [], [], None, "tt9000109"),
        # A second, almost empty entry for the first film. Wikidata has some of those.
        _film("Q110", "Papierhafen, Der", [2004], ["Q901"], None, "tt9000101"),
        _film("Q111", "Beneath the Ice", [2020], ["Q902"], 80, "tt9000111", "glacier-beneath-the-ice-2020"),
    )
}  # fmt: skip
SERIES = _film(
    "Q201", "Station Road", [2015], [], None, "tt9000201", types=("Q5398426",), genres=("Q911",), P8600="301"
)
ITEMS: Dict[str, Dict[str, Any]] = {**FILMS, "Q201": SERIES}
ARTICLES = {
    "The Paper Harbour (film)": "The Paper Harbour is a 2004 Swiss drama film ( ) about a ferry pilot.\n\nIt was shot on a lake.",
    "Nine Doors Down": "Nine Doors Down is a 1999 film.",
}
HIDDEN = "<span style='display: none;'>Mia Falk</span>"
PICTURES = {
    "Paper Harbour poster.jpg": {"LicenseShortName": "CC BY 4.0", "Artist": "<a href='x'>Mia Falk</a>" + HIDDEN},
    "Not free.jpg": {"LicenseShortName": "Fair use", "NonFree": "true"},
}


def _show(
    number: int, name: str, year: int, imdb: Optional[str], kind: str = "Scripted", seasons: Tuple[int, ...] = (3, 2)
) -> Dict[str, Any]:
    episodes = [
        {
            "season": s,
            "number": n,
            "name": "Part {}".format(n),
            "airdate": "{}-01-{:02}".format(year + s - 1, n),
            "runtime": 45,
        }
        for s, size in enumerate(seasons, 1)
        for n in range(1, size + 1)
    ]
    return {
        "id": number,
        "url": "https://www.tvmaze.com/shows/{}/show".format(number),
        "name": name,
        "type": kind,
        "language": "English",
        "genres": ["Drama"],
        "status": "Ended",
        "averageRuntime": 45,
        "premiered": "{}-01-01".format(year),
        "network": {"name": "Channel 9", "country": {"name": "Switzerland"}},
        "externals": {"imdb": imdb},
        "image": None,
        "summary": "<p>A <b>railway</b> town &amp; its people.</p>",
        "_embedded": {
            "episodes": episodes,
            "crew": [
                {"type": "Creator", "person": {"name": "Ines Vogel"}},
                {"type": "Producer", "person": {"name": "Nobody"}},
            ],
        },
    }


SHOWS = {
    301: _show(301, "Station Road", 2015, "tt9000201"),
    302: _show(302, "The Long Field", 2020, "tt9000302", "Documentary", (4,)),
}
OTHER_NAMES = {302: ["Das lange Feld"]}


class Pretend:
    """The server. `plan` can hold replies that are given once, before the usual ones."""

    def __init__(self) -> None:
        self.asked: List[Tuple[str, Dict[str, str], Dict[str, str]]] = []
        self.plan: List[Callable[[BaseHTTPRequestHandler], None]] = []
        self.busy = 0
        self.most_at_once = 0
        self.lock = threading.Lock()
        pretend = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                pretend.handle(self)

            def log_message(self, *args: Any) -> None:
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.address = "http://127.0.0.1:{}".format(self.http.server_port)
        self.thread = threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    @classmethod
    def for_test(cls, case: unittest.TestCase) -> "Pretend":
        pretend = cls()
        case.addCleanup(pretend.stop)
        return pretend

    def stop(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(5)

    def paths(self) -> List[str]:
        return [path for path, _, _ in self.asked]

    def handle(self, request: BaseHTTPRequestHandler) -> None:
        parts = urlsplit(request.path)
        query = {name: values[-1] for name, values in parse_qs(parts.query).items()}
        with self.lock:
            self.asked.append((parts.path, query, {k.lower(): v for k, v in request.headers.items()}))
            self.busy += 1
            self.most_at_once = max(self.most_at_once, self.busy)
            special = self.plan.pop(0) if self.plan else None
        try:
            if special:
                special(request)
                return
            if parts.path.startswith("/image/"):
                reply(request, 200, JPEG, "image/jpeg")
                return
            data = self.answer(parts.path, query)
            reply(request, 404 if data is None else 200, json.dumps(data).encode("utf-8"))
        finally:
            with self.lock:
                self.busy -= 1

    def answer(self, path: str, query: Dict[str, str]) -> Any:
        if path == "/www-wikidata":
            return _wikidata(query)
        if path == "/en-wikipedia":
            pages = [{"title": t, "extract": ARTICLES[t]} for t in query["titles"].split("|") if t in ARTICLES]
            return {"batchcomplete": True, "query": {"pages": pages}}
        if path == "/commons-wikimedia":
            return {
                "batchcomplete": True,
                "query": {"pages": [self.picture(t[5:]) for t in query["titles"].split("|")]},
            }
        if path == "/tvmaze/search/shows":
            words = query["q"].casefold()
            return [
                {"score": 0.9, "show": show}
                for number, show in SHOWS.items()
                if any(words in name.casefold() for name in [show["name"]] + OTHER_NAMES.get(number, []))
            ]
        if path == "/tvmaze/lookup/shows":
            return next((show for show in SHOWS.values() if show["externals"]["imdb"] == query["imdb"]), None)
        if path.endswith("/akas"):
            return [{"name": name, "country": None} for name in OTHER_NAMES.get(int(path.split("/")[-2]), [])]
        if path.startswith("/tvmaze/shows/"):
            return SHOWS.get(int(path.rsplit("/", 1)[-1]))
        return None

    def picture(self, name: str) -> Dict[str, Any]:
        info = {
            "url": "{}/image/original.jpg?tracking=1".format(self.address),
            "thumburl": "{}/image/small.jpg?tracking=1".format(self.address),
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Example.jpg",
            "width": 1000,
            "height": 1500,
            "extmetadata": {key: {"value": value} for key, value in PICTURES[name].items()},
        }
        return {"title": "File:" + name, "imageinfo": [info]}


def _wikidata(query: Dict[str, str]) -> Dict[str, Any]:
    if query["action"] == "wbgetentities":
        if "titles" in query:
            wanted = query["titles"].split("|")
            found = [e for e in ITEMS.values() if e["sitelinks"].get("enwiki", {}).get("title") in wanted]
            return {"entities": {e["id"]: e for e in found} or {"-1": {"missing": ""}}, "success": 1}
        entities = {}
        for q in query["ids"].split("|"):
            if q in ITEMS:
                entities[q] = ITEMS[q]
            elif q in NAMES:
                entities[q] = {"id": q, "labels": {"en": {"value": NAMES[q]}}}
            else:
                entities[q] = {"id": q, "missing": ""}
        return {"entities": entities, "success": 1}
    return {"batchcomplete": True, "query": {"search": [_hit(item) for item in _search(query["srsearch"])]}}


def _hit(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": item["id"],
        "titlesnippet": item["labels"]["en"]["value"],
        "snippet": item["descriptions"]["en"]["value"],
    }


def _search(text: str) -> List[Dict[str, Any]]:
    words = []
    found = list(ITEMS.values())
    for part in text.replace('inlabel:"', "").replace('"', "").split():
        if not part.startswith("haswbstatement:"):
            words.append(part.casefold().rstrip("~"))
            continue
        options = [option.partition("=")[::2] for option in part.partition(":")[2].split("|")]
        found = [item for item in found if any(_has(item, prop, value) for prop, value in options)]
    return [item for item in found if all(word in item["labels"]["en"]["value"].casefold() for word in words)]


def _has(item: Dict[str, Any], prop: str, value: str) -> bool:
    values = [s["mainsnak"]["datavalue"]["value"] for s in item["claims"].get(prop, [])]
    return value in [v.get("id") if isinstance(v, dict) else v for v in values]


def reply(
    request: BaseHTTPRequestHandler,
    status: int,
    body: bytes = b"",
    kind: str = "application/json",
    headers: Optional[Dict[str, str]] = None,
) -> None:
    if "gzip" in request.headers.get("Accept-Encoding", "") and kind == "application/json" and status == 200:
        body = gzip.compress(body)
        headers = dict(headers or {}, **{"Content-Encoding": "gzip"})
    request.send_response(status)
    request.send_header("Content-Type", kind)
    request.send_header("Content-Length", str(len(body)))
    for name, value in (headers or {}).items():
        request.send_header(name, value)
    request.end_headers()
    request.wfile.write(body)
