"""Films from Wikidata, descriptions from Wikipedia and free posters from Wikimedia Commons.

Wikidata describes films in numbered statements: P57 is the director, P577 the release
date, and so on. An entity is boiled down once to the few values Watchlist needs, and only
that short form is kept.
"""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple
from urllib.parse import quote

from ..text import ExternalId, clean_line, clean_text, match_key, parse_year, split_year
from . import Candidate, Details, Fact, Named, SourceBusy, SourceError, Wanted
from .cache import DAY, Cache
from .client import Client, Service
from .genres import is_documentary, tidy

WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA = "https://{}.wikipedia.org/w/api.php"
# The first of these with an article provides the description.
LANGUAGES = ("en", "fr", "de", "es", "it", "pt", "nl", "sv", "da", "no", "pl")

_API = Service("Wikidata", 0.3)
_FILES = Service("Wikimedia Commons", 0.3)
SERVICES: Dict[str, Service] = {
    "www.wikidata.org": _API,
    "commons.wikimedia.org": _API,
    "upload.wikimedia.org": _FILES,
    "thumb.wikimedia.org": _FILES,
}
IMAGE_HOSTS = ("upload.wikimedia.org", "thumb.wikimedia.org")
SERVICES.update({"{}.wikipedia.org".format(language): _API for language in LANGUAGES})

# "Instance of" values that mean a film, most used first. A search can only take a short list.
FILM_TYPES = (
    "Q11424",  # film
    "Q24862",  # short film
    "Q506240",  # television film
    "Q17517379",  # animated short film
    "Q202866",  # animated film
    "Q226730",  # silent film
    "Q20650540",  # anime film
    "Q18011172",  # film project
    "Q220898",  # original video animation
    "Q93204",  # documentary film
    "Q20667187",  # silent short film
    "Q130232",  # drama film
    "Q24869",  # feature film
    "Q29168811",  # animated feature film
    "Q98807719",  # animated television film
    "Q157443",  # comedy film
    "Q336144",  # anthology film
    "Q790192",  # experimental film
    "Q1261214",  # television special
)
SERIES_TYPES = (
    "Q5398426",  # television series
    "Q1259759",  # miniseries
    "Q15416",  # television program
    "Q581714",  # animated series
    "Q117467246",  # animated television series
    "Q526877",  # web series
    "Q63952888",  # anime television series
    "Q113671041",  # original net animation series
    "Q1366112",  # drama television series
)
_ONLY_FILMS = "haswbstatement:" + "|".join("P31=" + q for q in FILM_TYPES)
_DISAMBIGUATION = "Q4167410"
_FILM_POSTER = "Q374821"
_MINUTES = {"Q7727": 1.0, "Q11574": 1 / 60, "Q25235": 60.0}

# Identifiers of other sites: our name for them and the Wikidata property.
_ID_PROPERTIES = {
    "imdb": "P345",
    "tmdb_film": "P4947",
    "tmdb_series": "P4983",
    "letterboxd": "P6127",
    "tvmaze": "P8600",
}
_SHORT_COUNTRIES = {
    "United States of America": "United States",
    "People's Republic of China": "China",
    "Kingdom of the Netherlands": "Netherlands",
    "Kingdom of Denmark": "Denmark",
    "Republic of Ireland": "Ireland",
}
# Thumbnails come in fixed widths (20, 40, 60, 120, 250, 330, 500, 960). This one suits a phone.
_POSTER_WIDTH = 500
_BATCH = 25
_MAX_NAMES = 80
# Cached items start with this. Change the number whenever Entity changes.
_ITEM = "item2:"


class Entity(NamedTuple):
    """The part of a Wikidata item that matters here."""

    id: str
    kind: str
    title: str
    original_title: str
    names: List[str]
    year: Optional[int]
    years: List[int]
    runtime: Optional[int]
    directors: List[str]
    creators: List[str]
    genres: List[str]
    countries: List[str]
    types: List[str]
    articles: Dict[str, str]
    image: str
    ids: Dict[str, str]
    # Every identifier as "scheme=value", because an item can have more than one of a kind.
    codes: List[str]


# Reading Wikidata's own format


def _statements(entity: Dict[str, Any], prop: str) -> List[Dict[str, Any]]:
    """Statements with a real value, the preferred ones first and the withdrawn ones left out."""
    usable = [
        s
        for s in (entity.get("claims") or {}).get(prop, [])
        if s.get("rank") != "deprecated" and s.get("mainsnak", {}).get("snaktype") == "value"
    ]
    return sorted(usable, key=lambda s: s.get("rank") != "preferred")


def _values(entity: Dict[str, Any], prop: str) -> List[Any]:
    return [s["mainsnak"]["datavalue"]["value"] for s in _statements(entity, prop)]


def _items(entity: Dict[str, Any], prop: str) -> List[str]:
    found = [v.get("id") for v in _values(entity, prop) if isinstance(v, dict)]
    return list(dict.fromkeys(str(v) for v in found if v))


def _years(entity: Dict[str, Any]) -> Tuple[Optional[int], List[int]]:
    dated = []
    for statement in _statements(entity, "P577"):
        value = statement["mainsnak"]["datavalue"]["value"]
        found = re.match(r"\+(\d{4})-", str(value.get("time", "")))
        if found and value.get("precision", 0) >= 9 and parse_year(found.group(1)):
            dated.append((statement.get("rank") == "preferred", int(found.group(1))))
    preferred = [year for best, year in dated if best]
    everything = sorted({year for _, year in dated})
    if everything:
        return min(preferred or everything), everything
    described = (entity.get("descriptions") or {}).get("en", {}).get("value", "")
    mentioned = re.search(r"\b(?:18|19|20)\d\d\b", described)
    year = parse_year(mentioned.group(0)) if mentioned else None
    return year, [year] if year else []


def _runtime(entity: Dict[str, Any]) -> Optional[int]:
    lengths = []
    for statement in _statements(entity, "P2047"):
        value = statement["mainsnak"]["datavalue"]["value"]
        factor = _MINUTES.get(str(value.get("unit", "")).rsplit("/", 1)[-1])
        try:
            minutes = float(value.get("amount", 0)) * (factor or 0)
        except (TypeError, ValueError):
            continue
        if 1 <= minutes <= 60000:
            # A length for one particular version says less than the plain one.
            lengths.append((statement.get("rank") != "preferred", bool(statement.get("qualifiers")), minutes))
    lengths.sort(key=lambda entry: entry[:2])
    return round(lengths[0][2]) if lengths else None


def _titles(entity: Dict[str, Any]) -> Tuple[str, str, List[str]]:
    labels = {k: v.get("value", "") for k, v in (entity.get("labels") or {}).items()}
    official = [clean_line(v.get("text")) for v in _values(entity, "P1476") if isinstance(v, dict)]
    preferred = [labels.get(language) for language in ("en", "mul")]
    fallback = [labels.get(language) for language in LANGUAGES] + list(labels.values())
    options = [clean_line(name) for name in preferred + official[:1] + fallback]
    title = next((name for name in options if name), "")
    original = next((name for name in official if name), "")
    names: Dict[str, str] = {}
    aliases = [a.get("value") for group in (entity.get("aliases") or {}).values() for a in group]
    for name in official + list(labels.values()) + aliases:
        name = clean_line(name)
        if name:
            names.setdefault(match_key(name), name)
    return title, "" if original == title else original, list(names.values())[:_MAX_NAMES]


def _poster_file(entity: Dict[str, Any]) -> str:
    """A free poster on Commons. Other free pictures (a cast photo, a cinema) are not posters."""
    for name in _values(entity, "P3383"):
        return str(name)
    for statement in _statements(entity, "P18"):
        name = str(statement["mainsnak"]["datavalue"]["value"])
        roles = [
            q.get("datavalue", {}).get("value", {}).get("id")
            for q in (statement.get("qualifiers") or {}).get("P3831", [])
        ]
        if _FILM_POSTER in roles or re.search(r"poster|affiche|plakat|locandina|cartel\b|cartaz", name, re.I):
            return name
    return ""


def _kind(entity: Dict[str, Any], types: Sequence[str]) -> str:
    if any(t in FILM_TYPES for t in types):
        return "film"
    if any(t in SERIES_TYPES for t in types):
        return "series"
    if _DISAMBIGUATION in types:
        return ""
    claims = entity.get("claims") or {}
    # Unusual types: go by what kind of identifiers and facts the item has.
    if any(p in claims for p in ("P4983", "P8600", "P1113", "P2437")):
        return "series"
    if any(p in claims for p in ("P4947", "P6127")) or ("P57" in claims and "P2047" in claims):
        return "film"
    return ""


def boil_down(entity: Dict[str, Any]) -> Optional[Entity]:
    """Keep what matters of a Wikidata item, or None when it is not a film or series."""
    types = _items(entity, "P31")
    kind = _kind(entity, types)
    title, original, names = _titles(entity)
    if not kind or not title:
        return None
    year, years = _years(entity)
    ids = {"wikidata": str(entity["id"])}
    codes = []
    for scheme, prop in _ID_PROPERTIES.items():
        values = [str(v) for v in _values(entity, prop)]
        if scheme == "imdb":
            values = [v for v in values if v.startswith("tt")]
        if values:
            ids[scheme] = values[0]
            codes += ["{}={}".format(scheme, value) for value in values]
    if "letterboxd" in ids:
        # The address holds the name used on Letterboxd, which Wikidata itself does not always know.
        name, _, end = ids["letterboxd"].rpartition("-")
        names.append((name if name and end in map(str, years) else ids["letterboxd"]).replace("-", " "))
    articles = {}
    for language in LANGUAGES:
        article = (entity.get("sitelinks") or {}).get(language + "wiki", {}).get("title")
        if article:
            articles[language] = str(article)
    return Entity(
        id=str(entity["id"]),
        kind=kind,
        title=title,
        original_title=original,
        names=names,
        year=year,
        years=years,
        runtime=_runtime(entity),
        directors=_items(entity, "P57")[:12],
        creators=_items(entity, "P170")[:12],
        genres=_items(entity, "P136")[:12],
        countries=_items(entity, "P495")[:8],
        types=types[:8],
        articles=articles,
        image=_poster_file(entity),
        ids=ids,
        codes=codes,
    )


def slug(title: str) -> str:
    """The form Letterboxd uses in its addresses, which Wikidata stores for most films."""
    text = title.casefold().replace("½", " half")
    for letter, plain in (("ø", "o"), ("æ", "ae"), ("ß", "ss"), ("ł", "l"), ("đ", "d")):
        text = text.replace(letter, plain)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"['’‘`´.·]", "", text)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def tidy_intro(text: str, limit: int = 900) -> str:
    """The first paragraph or two, without the empty brackets that pronunciations leave behind."""
    text = clean_text(text, 20000)
    text = re.sub(r"\(\s*(?:[;,]\s*)?", "(", text)
    text = re.sub(r"\s*\(\s*\)", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    kept: List[str] = []
    for paragraph in paragraphs:
        if kept and sum(len(p) for p in kept) + len(paragraph) > limit:
            break
        kept.append(paragraph)
    result = "\n".join(kept)
    if len(result) <= limit * 1.4:
        return result
    cut = result[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > limit / 2 else cut.rsplit(" ", 1)[0] + "…"


def _strip_tags(text: Any) -> str:
    # Commons repeats some names in a part that readers do not see.
    seen = re.sub(r"<(\w+)[^>]*display:\s*none[^>]*>.*?</\1>", " ", str(text or ""), flags=re.S)
    return clean_line(html.unescape(re.sub(r"<[^>]*>", " ", seen)), 200)


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


class Wikimedia:
    def __init__(self, client: Client, cache: Cache, base: str = ""):
        """`base` replaces the real addresses in tests."""
        self.client = client
        self.cache = cache
        self.base = base

    # Requests

    def _call(self, url: str, params: Dict[str, Any], patient: bool) -> Dict[str, Any]:
        if self.base:
            site = re.sub(r"^https://(?:www\.)?([\w-]+)\.(\w+)\.org/.*$", r"\1-\2", url)
            url = "{}/{}".format(self.base, site)
        params = dict(params, format="json", formatversion="2")
        problem = ""
        for attempt in range(3):
            if attempt:
                self.client.pause(5 if patient else 0.5)
            answer = self.client.get_json(url, params, patient)
            if not isinstance(answer, dict):
                raise SourceError("Wikidata sent an answer that could not be read.")
            error = answer.get("error")
            if error:
                # Even refusals arrive as an ordinary answer. Most of them pass on their own.
                problem = clean_line(error.get("code"), 60) or "unknown error"
                if problem == "ratelimited" and not patient:
                    raise SourceBusy("Wikidata", 30)
            elif params["action"] == "query" and "query" not in answer and "batchcomplete" not in answer:
                problem = "empty answer"
            else:
                return answer
        raise SourceError("Wikidata could not answer ({}). Try again in a moment.".format(problem))

    def _search(self, query: str, limit: int, patient: bool, **more: Any) -> List[Dict[str, Any]]:
        params = {"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "srprop": "", "srinfo": ""}
        params.update(more)
        answer = self._call(WIKIDATA, params, patient)
        return list((answer.get("query") or {}).get("search") or [])

    def entities(self, ids: Iterable[str], patient: bool = False) -> Dict[str, Entity]:
        """Films and series by Wikidata number. Anything else is left out."""
        wanted = list(dict.fromkeys(ids))
        stored = self.cache.get_many((_ITEM + q for q in wanted), 7 * DAY)
        found: Dict[str, Entity] = {}
        for key, value in stored.items():
            if value:
                found[key[len(_ITEM) :]] = Entity(*value)
        missing = [q for q in wanted if _ITEM + q not in stored]
        for chunk in _chunks(missing, _BATCH):
            found.update(self._load({"ids": "|".join(chunk)}, chunk, patient))
        return found

    def _load(self, which: Dict[str, str], asked: Sequence[str], patient: bool) -> Dict[str, Entity]:
        params = {
            "action": "wbgetentities",
            "props": "labels|aliases|descriptions|claims|sitelinks",
            "sitefilter": "|".join(language + "wiki" for language in LANGUAGES),
        }
        params.update(which)
        answer = self._call(WIKIDATA, params, patient)
        found: Dict[str, Entity] = {}
        store: Dict[str, Any] = {_ITEM + q: None for q in asked}
        for key, raw in (answer.get("entities") or {}).items():
            if not isinstance(raw, dict) or "missing" in raw or not raw.get("id"):
                continue
            entity = boil_down(raw)
            store[_ITEM + raw["id"]] = entity
            if entity:
                found[raw["id"]] = entity
                # A merged item answers under its new number; keep the old one working.
                redirected = (raw.get("redirects") or {}).get("from")
                if redirected or key in asked:
                    found[redirected or key] = entity
        self.cache.put_many(store)
        return found

    def names(self, ids: Iterable[str], patient: bool = False) -> Dict[str, str]:
        """English names of people, genres and countries."""
        wanted = [q for q in dict.fromkeys(ids) if q]
        stored = self.cache.get_many("name:" + q for q in wanted)
        found = {key[5:]: value for key, value in stored.items()}
        missing = [q for q in wanted if q not in found]
        for chunk in _chunks(missing, 50):
            answer = self._call(
                WIKIDATA,
                {
                    "action": "wbgetentities",
                    "ids": "|".join(chunk),
                    "props": "labels",
                    "languages": "|".join(("mul",) + LANGUAGES),
                },
                patient,
            )
            fresh = {}
            for q, raw in (answer.get("entities") or {}).items():
                labels = {k: v.get("value", "") for k, v in (raw.get("labels") or {}).items()}
                options = [labels.get("en"), labels.get("mul")] + [labels.get(language) for language in LANGUAGES]
                name = clean_line(next((option for option in options if option), ""), 120)
                if name:
                    fresh[q] = name
            self.cache.put_many({"name:" + q: name for q, name in fresh.items()})
            found.update(fresh)
        return found

    # Finding titles

    def search(self, text: str, limit: int = 8) -> List[Candidate]:
        """Films by name, best known first, from a single quick request in most cases."""
        text = _searchable(text)
        if not text:
            return []
        # A year at the end helps to choose, but it is not part of the name.
        name, year = split_year(text)
        key = "search:" + match_key(text)
        rows = self.cache.get(key, DAY)
        if rows is None:
            rows = self._search_words(text)
            if not any(match_key(row[1]) == match_key(name) for row in rows):
                known = {row[0] for row in rows}
                rows = [row for row in self._search_names(name) if row[0] not in known] + rows
            if not rows:
                rows = self._search_words(" ".join(w + "~" if len(w) > 3 else w for w in name.split()))
            self.cache.put(key, rows)
        wanted = {match_key(name), match_key(text)}
        candidates = []
        for position, (q, title, description, other) in enumerate(rows):
            mentioned = re.search(r"\b(?:18|19|20)\d\d\b", description)
            candidate = Candidate(
                kind="film",
                title=title,
                year=parse_year(mentioned.group(0)) if mentioned else None,
                original_title=other,
                documentary=is_documentary([description]),
                note=description,
                ids={"wikidata": q},
                source="wikidata",
            )
            names = {match_key(title), match_key(other) if other else ""}
            starts = any(n.startswith(match_key(name) + " ") for n in names)
            closeness = 0 if names & wanted else 1 if starts else 2
            candidates.append((closeness, 0 if year and candidate.year == year else 1, position, candidate))
        return [entry[3] for entry in sorted(candidates, key=lambda entry: entry[:3])[:limit]]

    def _search_words(self, text: str) -> List[List[str]]:
        # Wikidata's own ranking is loose, so more is fetched than shown, to be sorted here.
        found = self._search(
            "{} {}".format(text, _ONLY_FILMS),
            20,
            False,
            srprop="titlesnippet|snippet",
            srqiprofile="popular_inclinks_pv",
            uselang="en",
        )
        rows = [[f["title"], _strip_tags(f.get("titlesnippet")), _strip_tags(f.get("snippet")), ""] for f in found]
        return [row for row in rows if row[1]]

    def _search_names(self, name: str) -> List[List[str]]:
        """A stricter search, for names made of very common words and names in other languages."""
        found = self._search('inlabel:"{}" {}'.format(name, _ONLY_FILMS), 20, False, srqiprofile="popular_inclinks_pv")
        ids = [f["title"] for f in found]
        if not ids:
            return []
        answer = self._call(
            WIKIDATA,
            {
                "action": "wbgetentities",
                "ids": "|".join(ids),
                "props": "labels|aliases|descriptions",
                "languages": "|".join(("mul",) + LANGUAGES),
            },
            False,
        )
        rows = []
        for q in ids:
            raw = (answer.get("entities") or {}).get(q) or {}
            title, _, names = _titles(raw)
            if title:
                same = next((n for n in names if match_key(n) == match_key(name)), "")
                description = (raw.get("descriptions") or {}).get("en", {}).get("value", "")
                rows.append([q, title, description, "" if match_key(same) == match_key(title) else same])
        return rows

    def lookup(self, references: Sequence[ExternalId], patient: bool = False) -> Dict[ExternalId, Entity]:
        """Entities by the identifiers of other sites."""
        result: Dict[ExternalId, Entity] = {}
        direct = [r for r in references if r.scheme == "wikidata"]
        for reference, entity in self._pick(direct, self.entities((r.value for r in direct), patient)):
            result[reference] = entity
        for scheme, prop in _ID_PROPERTIES.items():
            wanted = [r for r in dict.fromkeys(references) if r.scheme == scheme]
            for chunk in _chunks(wanted, 20):
                query = "haswbstatement:" + "|".join("{}={}".format(prop, r.value) for r in chunk)
                rows = self._search(query, 50, patient)
                entities = self.entities((row["title"] for row in rows), patient)
                # Some films have a second, almost empty entry. The one with the most names comes last and stays.
                ordered = sorted(entities.values(), key=lambda e: (len(e.names), -int(e.id[1:])))
                by_code = {code: entity for entity in ordered for code in entity.codes}
                for reference in chunk:
                    entity = by_code.get("{}={}".format(scheme, reference.value))
                    if entity:
                        result[reference] = entity
        return result

    @staticmethod
    def _pick(references: Sequence[ExternalId], entities: Dict[str, Entity]) -> List[Tuple[ExternalId, Entity]]:
        return [(r, entities[r.value]) for r in references if r.value in entities]

    def propose(self, wanted: Sequence[Wanted], patient: bool = False) -> List[List[Entity]]:
        """Films that carry the wanted names. Whole batches at a time, then one by one."""
        pool: Dict[str, Entity] = {}

        def open_questions() -> List[Wanted]:
            return [w for w in wanted if not any(_fits(w, e) for e in pool.values())]

        for chunk in _chunks(wanted, 20):
            pool.update(self._by_slug(chunk, patient))
        for chunk in _chunks(open_questions(), 16):
            pool.update(self._by_article(chunk, patient))
        # Without a year, the first film of a name is only one of its namesakes.
        unsettled = open_questions() + [w for w in wanted if not w.year]
        for want in list({id(w): w for w in unsettled}.values()):
            pool.update(self._by_text(want, patient))
        return [_closest(want, pool.values()) for want in wanted]

    def _by_slug(self, wanted: Sequence[Wanted], patient: bool) -> Dict[str, Entity]:
        slugs = []
        for want in wanted:
            for name in [want.title] + want.names[:2]:
                base = slug(name)[:120]
                if base:
                    slugs.append(base)
                if base and want.year:
                    # The last one is a second film with the same name in the same year.
                    slugs += ["{}-{}".format(base, want.year), "{}-{}-1".format(base, want.year)]
        found: Dict[str, Entity] = {}
        for chunk in _chunks(list(dict.fromkeys(slugs)), 40):
            rows = self._search("haswbstatement:" + "|".join("P6127=" + s for s in chunk), 80, patient)
            found.update(self.entities((row["title"] for row in rows), patient))
        return found

    def _by_article(self, wanted: Sequence[Wanted], patient: bool) -> Dict[str, Entity]:
        titles = []
        for want in wanted:
            name = re.sub(r"[|#<>\[\]{}]", " ", want.title).strip()
            if name:
                titles += [name, name + " (film)"] + (["{} ({} film)".format(name, want.year)] if want.year else [])
        found: Dict[str, Entity] = {}
        for chunk in _chunks(list(dict.fromkeys(titles)), 48):
            found.update(self._load({"sites": "enwiki", "titles": "|".join(chunk)}, (), patient))
        return found

    def _by_text(self, want: Wanted, patient: bool) -> Dict[str, Entity]:
        text = _searchable(want.title)
        if not text:
            return {}
        rows = self._search("{} {}".format(text, _ONLY_FILMS), 10, patient, srqiprofile="popular_inclinks_pv")
        found = self.entities((row["title"] for row in rows), patient)
        if not any(_fits(want, e) for e in found.values()):
            rows = self._search('inlabel:"{}" {}'.format(text, _ONLY_FILMS), 10, patient)
            found.update(self.entities((row["title"] for row in rows), patient))
        return found

    def by_director(self, director: str, limit: int = 20) -> List[str]:
        """Film numbers for one director, the most linked-to first."""
        key = "director:" + director
        stored = self.cache.get(key, 14 * DAY)
        if stored is None:
            rows = self._search(
                "haswbstatement:P57={} {}".format(director, _ONLY_FILMS), 40, False, srsort="incoming_links_desc"
            )
            stored = [row["title"] for row in rows]
            self.cache.put(key, stored)
        return list(stored[:limit])

    # Turning entities into what the app uses

    def candidates(self, entities: Sequence[Entity], patient: bool = False) -> List[Candidate]:
        names = self.names((q for e in entities for q in e.directors + e.genres + e.types), patient)
        return [
            Candidate(
                kind=e.kind,
                title=e.title,
                year=e.year,
                original_title=e.original_title,
                documentary=is_documentary(names.get(q, "") for q in e.genres + e.types),
                directors=[names[q] for q in e.directors if q in names],
                ids=dict(e.ids),
                source="wikidata",
                names=e.names,
                years=e.years,
            )
            for e in entities
        ]

    def details(self, entities: Sequence[Entity], patient: bool = False) -> List[Details]:
        """Everything about these titles. Text and posters are left out when they cannot be reached."""
        names = self.names(
            (q for e in entities for q in e.directors + e.creators + e.genres + e.countries + e.types), patient
        )
        texts: Dict[str, Fact] = {}
        posters: Dict[str, Fact] = {}
        complete = True
        try:
            texts = self._intros(entities, patient)
            posters = self._posters([e.image for e in entities if e.image], patient)
        except SourceError:
            if patient:
                raise
            complete = False
        result = []
        for e in entities:
            page = "https://www.wikidata.org/wiki/" + e.id

            def people(ids: Sequence[str]) -> List[Named]:
                return [Named(names[q], q) for q in ids if q in names]

            countries = [Named(_SHORT_COUNTRIES.get(n.name, n.name), n.ref) for n in people(e.countries)]
            labels = [names.get(q, "") for q in e.genres + e.types]
            values = {
                "title": e.title,
                "original_title": e.original_title,
                "year": e.year,
                "runtime": e.runtime,
                "documentary": is_documentary(labels),
                "genres": tidy(labels),
                "directors": people(e.directors),
                "creators": people(e.creators) if e.kind == "series" else [],
                "countries": countries,
            }
            facts = {
                field: Fact(value, "wikidata", page) for field, value in values.items() if value not in (None, "", [])
            }
            if e.id in texts:
                facts["overview"] = texts[e.id]
            if e.image in posters:
                facts["poster"] = posters[e.image]
            result.append(Details(e.kind, dict(e.ids), facts, complete))
        return result

    def _intros(self, entities: Sequence[Entity], patient: bool) -> Dict[str, Fact]:
        """The opening of the Wikipedia article, in English where there is one."""
        by_language: Dict[str, Dict[str, str]] = {}
        for e in entities:
            for language in LANGUAGES:
                if language in e.articles:
                    by_language.setdefault(language, {})[e.articles[language]] = e.id
                    break
        result: Dict[str, Fact] = {}
        for language, articles in by_language.items():
            for chunk in _chunks(sorted(articles), 20):
                answer = self._call(
                    WIKIPEDIA.format(language),
                    {
                        "action": "query",
                        "prop": "extracts",
                        "exintro": "1",
                        "explaintext": "1",
                        "exlimit": "20",
                        "redirects": "1",
                        "titles": "|".join(chunk),
                    },
                    patient,
                )
                query = answer.get("query") or {}
                moved = {m["to"]: m["from"] for m in query.get("redirects") or []}
                moved.update({m["to"]: moved.get(m["from"], m["from"]) for m in query.get("normalized") or []})
                for page in query.get("pages") or []:
                    title = page.get("title", "")
                    article = title if title in articles else moved.get(title, "")
                    text = tidy_intro(page.get("extract") or "")
                    if article in articles and text:
                        link = "https://{}.wikipedia.org/wiki/{}".format(
                            language, quote(title.replace(" ", "_"), "()',:!")
                        )
                        result[articles[article]] = Fact(text, "wikipedia", link)
        return result

    def _posters(self, files: Sequence[str], patient: bool) -> Dict[str, Fact]:
        """Addresses and credits of free posters. Commons only accepts free licences."""
        result: Dict[str, Fact] = {}
        for chunk in _chunks(sorted(set(files)), 40):
            answer = self._call(
                COMMONS,
                {
                    "action": "query",
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                    "iiurlwidth": str(_POSTER_WIDTH),
                    "iiextmetadatafilter": "Artist|LicenseShortName|NonFree",
                    "titles": "|".join("File:" + name for name in chunk),
                },
                patient,
            )
            query = answer.get("query") or {}
            original = {m["to"]: m["from"] for m in query.get("normalized") or []}
            for page in query.get("pages") or []:
                info = (page.get("imageinfo") or [{}])[0]
                title = page.get("title", "")
                name = original.get(title, title)[5:]
                meta = {key: _strip_tags(entry.get("value")) for key, entry in (info.get("extmetadata") or {}).items()}
                upright = (info.get("height") or 0) >= (info.get("width") or 1) * 1.1
                licence = meta.get("LicenseShortName", "")
                if not info.get("url") or not upright or not licence or meta.get("NonFree"):
                    continue
                author = meta.get("Artist", "")
                known = author.lower() not in ("unknown", "unknown author", "unknown artist")
                credit = ", ".join(part for part in (author if known else "", licence) if part)
                small = info.get("thumburl") if (info.get("width") or 0) > _POSTER_WIDTH else ""
                address = str(small or info["url"]).split("?")[0]
                result[name] = Fact(address, "commons", info.get("descriptionurl") or "", credit)
        return result


def _searchable(text: str) -> str:
    """Words only, so nothing typed in is read as a search command."""
    text = re.sub(r"[^\w\s'’.,&½()-]|_", " ", clean_line(text, 200))
    return " ".join(word.lstrip("-") for word in text.split() if word.strip("-'’.,&()"))


def _closeness(want: Wanted, entity: Entity) -> float:
    """1 for the same name, otherwise the share of words two names have in common."""
    keys = [match_key(name) for name in [want.title] + want.names if name]
    best = 0.0
    for name in [entity.title] + entity.names:
        other = match_key(name)
        for key in keys:
            if key == other:
                return 1.0
            ours, theirs = set(key.split()), set(other.split())
            if ours and theirs:
                best = max(best, 0.95 * len(ours & theirs) / len(ours | theirs))
    return best


def _years_apart(want: Wanted, entity: Entity) -> int:
    if not want.year or not entity.years:
        return 0
    return min(abs(want.year - year) for year in entity.years)


def _fits(want: Wanted, entity: Entity) -> bool:
    return _closeness(want, entity) == 1.0 and _years_apart(want, entity) <= 1


def _closest(want: Wanted, entities: Iterable[Entity]) -> List[Entity]:
    """The few that come nearest, best first. Judging them is up to the importer."""
    scored = []
    for position, entity in enumerate(entities):
        closeness = _closeness(want, entity)
        if closeness >= 0.5:
            scored.append((-closeness, _years_apart(want, entity), position, entity))
    scored.sort(key=lambda entry: entry[:3])
    return [entry[3] for entry in scored[:8]]
