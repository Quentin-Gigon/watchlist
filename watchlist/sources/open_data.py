"""Wikidata, Wikipedia, Commons and TVmaze, with optional TMDB details by exact ID."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar
from urllib.parse import urlsplit

from .. import matching
from ..text import ExternalId, match_key, split_year
from . import Candidate, Details, Found, Seed, Source, SourceError, Suggestion, Wanted, tvmaze, wikimedia
from .cache import Cache
from .client import Client, Service
from .tmdb import IMAGES as TMDB_IMAGES, TMDB
from .wikimedia import Entity

T = TypeVar("T")
MAX_IMAGE = 6 * 1024 * 1024


class OpenData(Source):
    available = True
    image_hosts = wikimedia.IMAGE_HOSTS + (tvmaze.IMAGES,)

    def __init__(
        self,
        user_agent: str,
        cache_dir: Optional[Path] = None,
        stop: Optional[threading.Event] = None,
        pretend_server: str = "",
        tmdb_token: Optional[str] = None,
    ):
        """`pretend_server` points every request at a test server on this computer."""
        self.cache = Cache(cache_dir / "answers.db" if cache_dir else ":memory:")
        services: Dict[str, Service] = dict(wikimedia.SERVICES)
        services.update(tvmaze.SERVICES)
        if tmdb_token and not pretend_server:
            services.update({"api.themoviedb.org": Service("TMDB", 0.25), TMDB_IMAGES: Service("TMDB images", 0.1)})
        insecure: Tuple[str, ...] = ()
        if pretend_server:
            host = urlsplit(pretend_server).netloc
            services = {host: Service("The test service", 0.0)}
            insecure = (host,)
            self.image_hosts = (host,)
        self.client = Client(user_agent, services, stop, insecure)
        self.films = wikimedia.Wikimedia(self.client, self.cache, pretend_server)
        self.shows = tvmaze.TVmaze(
            self.client, self.cache, pretend_server + "/tvmaze" if pretend_server else tvmaze.API
        )
        self.tmdb = TMDB(self.client, self.cache, tmdb_token) if tmdb_token and not pretend_server else None
        if self.tmdb:
            self.image_hosts += (TMDB_IMAGES,)

    # Searching

    def search(self, text: str, kind: Optional[str] = None, limit: int = 8) -> Found:
        jobs: List[Callable[[], Tuple[List[Candidate], bool]]] = []
        if kind in (None, "film"):
            jobs.append(lambda: (self.films.search(text, limit), True))
        if kind in (None, "series"):
            jobs.append(lambda: self.shows.search(text, limit))
        lists: List[Tuple[List[Candidate], bool]] = []
        problems: List[str] = []
        with ThreadPoolExecutor(len(jobs)) as pool:
            for future in [pool.submit(job) for job in jobs]:
                try:
                    lists.append(future.result())
                except SourceError as error:
                    problems.append(str(error))
        if not lists:
            raise SourceError(" ".join(problems))
        # Loose matches only help when there is nothing better.
        good = [candidates for candidates, is_good in lists if candidates and is_good]
        return Found(_blend(text, good or [candidates for candidates, _ in lists])[:limit], problems)

    def lookup(self, references: Sequence[ExternalId], patient: bool = False) -> Dict[ExternalId, Candidate]:
        result: Dict[ExternalId, Candidate] = {}
        rest = []
        for reference in dict.fromkeys(references):
            if reference.scheme == "tvmaze":
                show = self.shows.by_id(reference.value, patient)
                if show:
                    result[reference] = show
            else:
                rest.append(reference)
        entities = self.films.lookup(rest, patient) if rest else {}
        films = {r: e for r, e in entities.items() if e.kind == "film"}
        for (reference, _), candidate in zip(films.items(), self.films.candidates(list(films.values()), patient)):
            result[reference] = candidate
        for reference in rest:
            entity = entities.get(reference)
            if reference in result:
                continue
            show = self._show_for(entity, patient) if entity else None
            if not show and not entity and reference.scheme == "imdb":
                show = self.shows.by_imdb(reference.value, patient)
            if show:
                if reference.scheme not in show.ids:
                    show.ids[reference.scheme] = reference.value
                result[reference] = show
            elif entity:
                result[reference] = self.films.candidates([entity], patient)[0]
        if self.tmdb:
            for reference in rest:
                if reference in result:
                    continue
                kinds = (
                    ["film"]
                    if reference.scheme == "tmdb_film"
                    else ["series"]
                    if reference.scheme == "tmdb_series"
                    else ["film", "series"]
                    if reference.scheme == "imdb"
                    else []
                )
                for kind in kinds:
                    try:
                        details = self.tmdb.details(kind, {reference.scheme: reference.value}, patient)
                    except SourceError:
                        break
                    title = details.facts.get("title") if details else None
                    if title:
                        year = details.facts.get("year")
                        original = details.facts.get("original_title")
                        result[reference] = Candidate(
                            kind=kind,
                            title=str(title.value),
                            year=year.value if year else None,
                            original_title=str(original.value) if original else "",
                            ids=details.ids,
                            source="tmdb",
                        )
                        break
        return result

    def _show_for(self, entity: Entity, patient: bool) -> Optional[Candidate]:
        """The TVmaze entry for a series that Wikidata knows."""
        show = None
        if "tvmaze" in entity.ids and entity.ids["tvmaze"].isdecimal():
            show = self.shows.by_id(entity.ids["tvmaze"], patient)
        if not show and "imdb" in entity.ids:
            show = self.shows.by_imdb(entity.ids["imdb"], patient)
        if not show and entity.year:
            show = self._show_by_name(entity, patient)
        if show:
            show.ids = dict(entity.ids, **show.ids)
            show.names = entity.names
        return show

    def _show_by_name(self, entity: Entity, patient: bool) -> Optional[Candidate]:
        """For the few series without a number in common: the same name from the same year."""
        want = Wanted(entity.title, entity.year, "series", names=entity.names)
        shows = [
            show
            for show in self.shows.search(entity.title, 8, patient)[0]
            if show.ids.get("imdb") in (None, entity.ids.get("imdb"))
        ]
        verdict = matching.by_name(want, shows)
        return verdict.candidates[0] if verdict.outcome == matching.MATCHED else None

    def propose(self, wanted: Sequence[Wanted], patient: bool = False) -> List[List[Candidate]]:
        result: List[List[Candidate]] = [[] for _ in wanted]
        films = [i for i, want in enumerate(wanted) if want.kind != "series"]
        if films:
            groups = self.films.propose([wanted[i] for i in films], patient)
            flat = {e.id: e for group in groups for e in group}
            candidates = dict(zip(flat, self.films.candidates(list(flat.values()), patient)))
            for i, group in zip(films, groups):
                result[i] = [candidates[e.id] for e in group]

        def named(want: Wanted, candidates: Sequence[Candidate]) -> bool:
            return any(match_key(want.title) in map(match_key, [c.title] + c.names) for c in candidates)

        for i, want in enumerate(wanted):
            if want.kind == "series" or (want.kind is None and not named(want, result[i])):
                shows = self.shows.search(want.title, 8, patient)[0]
                if not named(want, shows):
                    for show in shows[:3]:
                        show.names = self.shows.names(show.ids["tvmaze"], patient)
                result[i] = result[i] + shows
        return result

    # Details

    def details(self, kind: str, ids: Dict[str, str], patient: bool = False) -> Optional[Details]:
        if ids and not ({"tvmaze", "wikidata", "tmdb_film", "tmdb_series"} & set(ids)):
            # Known by a number from elsewhere only. Someone may have added it to Wikidata since.
            reference = ExternalId(*next(iter(ids.items())))
            known = self.lookup([reference], patient).get(reference)
            if not known or known.kind != kind:
                return None
            ids = known.ids
        found = None
        if ids.get("tvmaze", "").isdecimal() and kind == "series":
            found = self.shows.details(ids["tvmaze"], patient)
        if not found and "wikidata" in ids:
            entity = self.films.entities([ids["wikidata"]], patient).get(ids["wikidata"])
            if entity:
                found = self.films.details([entity], patient)[0]
        return self._with_tmdb(found, kind, ids, patient)

    def details_many(self, items: Sequence[Tuple[str, Dict[str, str]]]) -> List[Optional[Details]]:
        result: List[Optional[Details]] = [None] * len(items)
        films = {}
        for i, (kind, ids) in enumerate(items):
            if kind == "film" and "wikidata" in ids:
                films[i] = ids["wikidata"]
            else:
                result[i] = self.details(kind, ids, patient=True)
        entities = self.films.entities(films.values(), patient=True)
        known = [q for q in dict.fromkeys(films.values()) if q in entities]
        described = dict(zip(known, self.films.details([entities[q] for q in known], patient=True)))
        for i, q in films.items():
            result[i] = described.get(q)
        return [self._with_tmdb(details, kind, ids, patient=True) for (kind, ids), details in zip(items, result)]

    def _with_tmdb(
        self, details: Optional[Details], kind: str, ids: Dict[str, str], patient: bool
    ) -> Optional[Details]:
        if not self.tmdb:
            return details
        try:
            extra = self.tmdb.details(kind, details.ids if details else ids, patient)
        except SourceError:
            if details:
                details.complete = False
            return details
        if not extra:
            return details
        if not details:
            return extra
        # Keep the existing open source data when it is present; TMDB fills holes such as posters.
        facts = dict(extra.facts)
        facts.update(details.facts)
        return Details(details.kind, dict(extra.ids, **details.ids), facts, details.complete and extra.complete)

    def by_directors(self, seeds: Sequence[Seed], limit: int = 12) -> List[Suggestion]:
        """Each director in turn, so one very productive name does not fill the list."""
        numbers = [self.films.by_director(seed.ref, 14) for seed in seeds]
        entities = self.films.entities(q for group in numbers for q in group[:8])
        films = [e for e in entities.values() if e.kind == "film" and e.year]
        candidates = {e.id: c for e, c in zip(films, self.films.candidates(films))}
        result: List[Suggestion] = []
        used = set()
        for place in range(8):
            for seed, group in zip(seeds, numbers):
                q = group[place] if place < len(group) else ""
                # Someone else may have directed it with them, but the name has to be there.
                if q in candidates and q not in used and seed.ref in entities[q].directors:
                    used.add(q)
                    result.append(Suggestion(candidates[q], seed))
        return result[:limit]

    def image(self, url: str, small: bool = False) -> Optional[bytes]:
        if small:
            url = url.replace("/original_untouched/", "/medium_portrait/")
            url = url.replace("/t/p/original/", "/t/p/w342/")
        else:
            url = url.replace("/t/p/original/", "/t/p/w780/")
        return self.client.get_bytes(url, MAX_IMAGE)

    def tidy(self) -> None:
        self.cache.prune()

    def close(self) -> None:
        self.cache.close()


def _blend(text: str, lists: Sequence[List[Candidate]]) -> List[Candidate]:
    """Exact names first, those from the right year before others, then films and series in turn."""
    name, year = split_year(text)
    turns: List[Tuple[int, int, int, Any]] = []
    for which, candidates in enumerate(lists):
        for place, candidate in enumerate(candidates):
            names = {match_key(n) for n in (candidate.title, candidate.original_title) if n}
            same = match_key(name) in names
            exact = match_key(text) in names or (same and candidate.year == year)
            turns.append((0 if exact else 1 if same else 2, place, which, candidate))
    return [turn[3] for turn in sorted(turns, key=lambda turn: turn[:3])]
