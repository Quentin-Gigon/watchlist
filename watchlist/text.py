"""Small helpers for cleaning, comparing and recognising text."""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from typing import Any, NamedTuple, Optional, Tuple
from urllib.parse import unquote, urlsplit

MAX_TITLE = 300
MAX_NOTE = 5000
MAX_LINK = 2000
FIRST_YEAR = 1870
LAST_YEAR = 2200

_ARTICLES_AT_END = re.compile(r"^(.+), (the|a|an|le|la|les|l'|der|die|das|il|lo|el|los|las)$", re.I)
_LEADING_ARTICLE = re.compile(r"^(the|a|an) (?=\S)")
_LETTERS = str.maketrans(
    {"ø": "o", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe", "ı": "i", "½": " 1/2"}
)


def clean_line(value: Any, limit: int = MAX_TITLE) -> str:
    """One line of plain text: no control characters, no runs of spaces."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(value or ""))
    return " ".join(text.split())[:limit].strip()


def clean_text(value: Any, limit: int = MAX_NOTE) -> str:
    """Longer text that may have line breaks."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) != "Cc")
    return text.strip()[:limit]


def clean_link(value: Any) -> Optional[str]:
    """A web address that is safe to show as a link, '' when empty, or None when it is not one."""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > MAX_LINK or re.search(r"[\s\x00-\x1f\x7f<>\"\\]", text):
        return None
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return text


def match_key(title: str) -> str:
    """Reduce a title to the part that matters when comparing or sorting."""
    text = clean_line(title)
    at_end = _ARTICLES_AT_END.match(text)
    if at_end:
        joiner = "" if at_end.group(2).endswith("'") else " "
        text = at_end.group(2) + joiner + at_end.group(1)
    text = text.casefold().translate(_LETTERS)
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"['’‘`´ʼ]", "", text).replace("&", " and ")
    text = " ".join(re.sub(r"[^\w]+|_", " ", text).split())
    return _LEADING_ARTICLE.sub("", text) or clean_line(title).casefold()


def parse_date(value: Any) -> Optional[str]:
    """A real calendar date since there are films, as YYYY-MM-DD, or None."""
    text = str(value or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        date = dt.date.fromisoformat(text)
    except ValueError:
        return None
    return date.isoformat() if date.year >= FIRST_YEAR else None


def parse_year(value: Any) -> Optional[int]:
    found = re.match(r"\s*(\d{4})(?!\d)", str(value or ""))
    if not found:
        return None
    year = int(found.group(1))
    return year if FIRST_YEAR <= year <= LAST_YEAR else None


def split_year(text: str) -> Tuple[str, Optional[int]]:
    """“Heat 1995” or “Heat (1995)” as a name and a year. A name that is nothing but a year stays a name."""
    found = re.search(r"\s*\(?\b((?:18|19|20)\d\d)\)?$", text)
    if not found or not found.start():
        return text, None
    return text[: found.start()], int(found.group(1))


class ExternalId(NamedTuple):
    scheme: str
    value: str


def parse_reference(text: Any) -> Optional[ExternalId]:
    """Recognise a pasted link or identifier for a film or series on a well-known site."""
    raw = str(text or "").strip()
    bare = re.fullmatch(r"(tt\d{7,10}|Q[1-9]\d{0,11})", raw)
    if bare:
        value = bare.group(1)
        return ExternalId("imdb" if value.startswith("tt") else "wikidata", value)
    if re.match(r"(www\.|m\.)?(imdb|themoviedb|letterboxd|wikidata|tvmaze)\.\w+/", raw, re.I):
        raw = "https://" + raw
    if not clean_link(raw):
        return None
    parts = urlsplit(raw)
    host = re.sub(r"^(www|m)\.", "", (parts.hostname or "").lower())
    path = unquote(parts.path)
    rules = (
        ("imdb.com", r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?title/(tt\d{7,10})(?:/|$)", "imdb"),
        ("themoviedb.org", r"/movie/(\d{1,10})(?:\D|$)", "tmdb_film"),
        ("themoviedb.org", r"/tv/(\d{1,10})(?:\D|$)", "tmdb_series"),
        ("letterboxd.com", r"/(?:[\w-]+/)?film/([a-z0-9-]{1,200})(?:/|$)", "letterboxd"),
        ("wikidata.org", r"/(?:wiki|entity)/(Q[1-9]\d{0,11})$", "wikidata"),
        ("tvmaze.com", r"/shows/(\d{1,10})(?:/|$)", "tvmaze"),
    )
    for site, pattern, scheme in rules:
        if host == site:
            found = re.match(pattern, path, re.I if scheme != "wikidata" else 0)
            if found:
                return ExternalId(scheme, found.group(1).lower() if scheme != "wikidata" else found.group(1))
    return None


def parse_json(text: str) -> Any:
    """JSON from outside. A text cut in the middle of an emoji ends in half a character. Nobody can store that."""
    data = json.loads(text)
    if re.search(r"\\u[dD][89a-fA-F]", text):
        data = json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace"))
    return data


def whole_number(text: str) -> Optional[int]:
    """A number in plain digits, or None. Python also calls ² a digit, but cannot count with it."""
    text = text.strip()
    return int(text) if re.fullmatch(r"-?[0-9]{1,15}", text) else None


def plural(count: int, one: str, many: Optional[str] = None) -> str:
    return "{} {}".format(count, one if count == 1 else many or one + "s")


def number(value: float) -> str:
    """8.0 reads as 8, 7.25 reads as 7.3."""
    text = "{:.1f}".format(value + 1e-9)
    return text[:-2] if text.endswith(".0") else text
