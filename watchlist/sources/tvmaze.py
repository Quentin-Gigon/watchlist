"""Series, episodes and series posters from TVmaze (CC BY-SA 4.0, with credit and a link)."""

from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..text import clean_line, clean_text, parse_date, parse_year, split_year
from . import Candidate, Details, Episode, Fact, Named
from .cache import DAY, Cache
from .client import Client, Service
from .genres import tidy

API = "https://api.tvmaze.com"
IMAGES = "static.tvmaze.com"
# The search forgives typos, which also brings in shows that only look a little alike.
GOOD_SCORE = 0.5
# TVmaze allows at least 20 calls in 10 seconds.
SERVICES: Dict[str, Service] = {
    "api.tvmaze.com": Service("TVmaze", 0.5),
    IMAGES: Service("TVmaze images", 0.1),
}
_ENDED = {"Ended": True, "Running": False, "In Development": False}


def _plain(text: Any) -> str:
    """Summaries come as simple HTML."""
    text = re.sub(r"</p>\s*<p>|<br\s*/?>", "\n", str(text or ""))
    text = html.unescape(re.sub(r"<[^>]*>", "", text))
    return clean_text(re.sub(r"[ \t]+", " ", text), 2000)


def _broadcaster(show: Dict[str, Any]) -> Dict[str, Any]:
    return show.get("network") or show.get("webChannel") or {}


def _ids(show: Dict[str, Any]) -> Dict[str, str]:
    ids = {"tvmaze": str(show["id"])}
    imdb = (show.get("externals") or {}).get("imdb")
    if imdb and re.fullmatch(r"tt\d{7,10}", str(imdb)):
        ids["imdb"] = str(imdb)
    return ids


def candidate(show: Dict[str, Any]) -> Candidate:
    note = ", ".join(
        part for part in (clean_line(_broadcaster(show).get("name"), 60), clean_line(show.get("language"), 40)) if part
    )
    year = parse_year(show.get("premiered"))
    return Candidate(
        kind="series",
        title=clean_line(show.get("name")),
        year=year,
        documentary=show.get("type") == "Documentary",
        note=note,
        ids=_ids(show),
        source="tvmaze",
        years=[year] if year else [],
    )


class TVmaze:
    def __init__(self, client: Client, cache: Cache, base: str = API):
        self.client = client
        self.cache = cache
        self.base = base

    def search(self, text: str, limit: int = 8, patient: bool = False) -> Tuple[List[Candidate], bool]:
        """Matching shows, and whether they are good matches rather than loose ones."""
        text = clean_line(text, 200)
        if not text:
            return [], False
        shows = self._search(text, patient)
        good = [candidate(show) for score, show in shows if score >= GOOD_SCORE]
        name, year = split_year(text)
        if not good and year:
            # TVmaze takes the year for a part of the name. Some names do end in one, so this comes second.
            shows = self._search(name, patient)
            good = [candidate(show) for score, show in shows if score >= GOOD_SCORE]
            good.sort(key=lambda show: show.year != year)
        return (good or [candidate(show) for _, show in shows])[:limit], bool(good)

    def _search(self, text: str, patient: bool) -> List[Any]:
        key = "tvsearch:" + text.casefold()
        shows = self.cache.get(key, DAY)
        if shows is None:
            answer = self.client.get_json(self.base + "/search/shows", {"q": text}, patient) or []
            shows = [[float(entry.get("score") or 0), _short(entry["show"])] for entry in answer if entry.get("show")]
            self.cache.put(key, shows)
        return list(shows)

    def names(self, number: str, patient: bool = False) -> List[str]:
        """What a show is called elsewhere. TVmaze files most series under their original name."""
        key = "tvnames:" + number
        names = self.cache.get(key, 30 * DAY)
        if names is None:
            answer = self.client.get_json("{}/shows/{}/akas".format(self.base, int(number)), None, patient) or []
            names = [clean_line(entry["name"]) for entry in answer if entry.get("name")]
            self.cache.put(key, names)
        return list(names)

    def by_imdb(self, imdb: str, patient: bool = False) -> Optional[Candidate]:
        key = "tvimdb:" + imdb
        show = self.cache.get(key, DAY)
        if show is None:
            show = self.client.get_json(self.base + "/lookup/shows", {"imdb": imdb}, patient)
            show = _short(show) if show else {}
            self.cache.put(key, show)
        return candidate(show) if show else None

    def by_id(self, number: str, patient: bool = False) -> Optional[Candidate]:
        show = self.client.get_json("{}/shows/{}".format(self.base, int(number)), None, patient)
        return candidate(show) if show else None

    def details(self, number: str, patient: bool = False) -> Optional[Details]:
        """One request brings the show, its episodes and its crew."""
        show = self.client.get_json(
            "{}/shows/{}".format(self.base, int(number)), {"embed[]": ["episodes", "crew"]}, patient
        )
        if not show:
            return None
        embedded = show.get("_embedded") or {}
        creators: List[Named] = []
        for entry in embedded.get("crew") or []:
            name = clean_line((entry.get("person") or {}).get("name"), 120)
            if entry.get("type") == "Creator" and name and name not in (c.name for c in creators):
                creators.append(Named(name))
        episodes = _episodes(embedded.get("episodes") or [])
        lengths = sorted(e.runtime for e in episodes if e.runtime)
        country = clean_line((_broadcaster(show).get("country") or {}).get("name"), 60)
        poster = (show.get("image") or {}).get("original") or (show.get("image") or {}).get("medium")
        short = candidate(show)
        values: Dict[str, Any] = {
            "title": short.title,
            "year": short.year,
            "documentary": short.documentary,
            # Per episode: the usual length, not that of a long finale.
            "runtime": show.get("averageRuntime")
            or show.get("runtime")
            or (lengths[len(lengths) // 2] if lengths else None),
            "overview": _plain(show.get("summary")),
            "ended": _ENDED.get(show.get("status") or ""),
            "genres": tidy(show.get("genres") or []),
            "creators": creators,
            "countries": [Named(country)] if country else [],
            "episodes": episodes,
        }
        page = str(show.get("url") or "https://www.tvmaze.com/shows/{}".format(number))
        facts = {field: Fact(value, "tvmaze", page) for field, value in values.items() if value not in (None, "", [])}
        if poster:
            facts["poster"] = Fact(str(poster), "tvmaze", page, "TVmaze")
        return Details("series", short.ids, facts)


def _short(show: Dict[str, Any]) -> Dict[str, Any]:
    """The few fields needed to tell shows apart, so the cache stays small."""
    keep = ("id", "name", "type", "language", "premiered", "externals")
    result = {key: show.get(key) for key in keep}
    result["network"] = {"name": _broadcaster(show).get("name")}
    return result


def _episodes(rows: Sequence[Dict[str, Any]]) -> List[Episode]:
    result = []
    for row in rows:
        season, number = row.get("season"), row.get("number")
        if isinstance(season, int) and isinstance(number, int) and season >= 0 and number >= 0:
            runtime = row.get("runtime")
            result.append(
                Episode(
                    season,
                    number,
                    clean_line(row.get("name"), 200),
                    runtime if isinstance(runtime, int) and runtime > 0 else None,
                    parse_date(row.get("airdate")),
                )
            )
    return result
