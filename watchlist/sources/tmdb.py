"""Optional TMDB metadata for titles that already have an exact TMDB or IMDb identifier."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..text import clean_line, clean_text, parse_year
from . import Details, Fact
from .cache import Cache, DAY
from .client import Client
from .genres import tidy

API = "https://api.themoviedb.org/3"
IMAGES = "image.tmdb.org"
IMAGE_BASE = "https://image.tmdb.org/t/p/original"
PAGE_BASE = "https://www.themoviedb.org"
TOKEN_HEADER = "Authorization"
_NUMBER = re.compile(r"\d{1,10}\Z")
_IMDB = re.compile(r"tt\d{7,10}\Z")


class TMDB:
    """Fetch details only through stable IDs, so a similarly named title is never guessed."""

    def __init__(self, client: Client, cache: Cache, token: str, base: str = API):
        self.client = client
        self.cache = cache
        self.token = token.strip()
        self.base = base.rstrip("/")

    def details(self, kind: str, ids: Dict[str, str], patient: bool = False) -> Optional[Details]:
        if kind not in ("film", "series"):
            return None
        scheme = "tmdb_film" if kind == "film" else "tmdb_series"
        number = str(ids.get(scheme) or "")
        if not _NUMBER.fullmatch(number):
            imdb = str(ids.get("imdb") or "")
            if not _IMDB.fullmatch(imdb):
                return None
            found = self._get("find:" + imdb, self.base + "/find/" + imdb, {"external_source": "imdb_id"}, patient) or {}
            rows = found.get("movie_results" if kind == "film" else "tv_results") or []
            number = str(rows[0].get("id") or "") if rows else ""
            if not _NUMBER.fullmatch(number):
                return None

        path = "/movie/{}".format(number) if kind == "film" else "/tv/{}".format(number)
        payload = self._get("details:{}:{}".format(kind, number), self.base + path, {"language": "en-US"}, patient)
        if not isinstance(payload, dict) or str(payload.get("id") or "") != number:
            return None

        title_field, date_field = ("title", "release_date") if kind == "film" else ("name", "first_air_date")
        page_kind = "movie" if kind == "film" else "tv"
        page = "{}/{}/{}".format(PAGE_BASE, page_kind, number)

        def fact(value: Any) -> Fact:
            return Fact(value, "tmdb", page, "TMDB")

        title = clean_line(payload.get(title_field), 300)
        original_field = "original_title" if kind == "film" else "original_name"
        original_title = clean_line(payload.get(original_field), 300)
        year = parse_year(payload.get(date_field))
        runtime = payload.get("runtime") if kind == "film" else next(
            (item for item in payload.get("episode_run_time") or [] if isinstance(item, int) and item > 0), None
        )
        overview = clean_text(payload.get("overview"), 2000)
        poster_path = payload.get("poster_path")
        poster = IMAGE_BASE + poster_path if isinstance(poster_path, str) and re.fullmatch(r"/[\w.\-/]+", poster_path) else ""
        if poster and ".." in poster_path:
            poster = ""
        genres = tidy([clean_line(item.get("name"), 80) for item in payload.get("genres") or [] if isinstance(item, dict)])

        facts = {}
        for name, value in (
            ("title", title),
            ("original_title", original_title),
            ("year", year),
            ("runtime", runtime if isinstance(runtime, int) and runtime > 0 else None),
            ("overview", overview),
            ("poster", poster),
            ("genres", genres),
        ):
            if value not in (None, "", []):
                facts[name] = fact(value)

        result_ids = dict(ids)
        result_ids[scheme] = number
        return Details(kind, result_ids, facts)

    def _headers(self) -> Dict[str, str]:
        return {TOKEN_HEADER: "Bearer " + self.token}

    def _get(self, key: str, url: str, params: Dict[str, str], patient: bool) -> Any:
        cached = self.cache.get("tmdb:" + key, 60 * DAY)
        if cached is not None:
            return cached
        answer = self.client.get_json(url, params, patient, self._headers())
        if answer is not None:
            self.cache.put("tmdb:" + key, answer)
        return answer
