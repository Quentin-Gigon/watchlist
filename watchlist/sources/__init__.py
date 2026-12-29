"""Where film and series details come from.

The rest of the app only knows the small interface in this file, so a source can be
added or replaced without touching the library, the web pages or the MCP tools.
Every single detail carries the name of its source, which is stored next to it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ..text import ExternalId

# The details a source can fill in. Everything else about a title belongs to the owner.
FIELDS = (
    "title",
    "original_title",
    "year",
    "documentary",
    "runtime",
    "overview",
    "poster",
    "ended",
    "genres",
    "directors",
    "creators",
    "countries",
    "episodes",
)


class SourceError(Exception):
    """A source could not answer. The message is shown to the person as it is."""


class SourceBusy(SourceError):
    """A source asked for a pause that is too long to wait for right now."""

    def __init__(self, label: str, seconds: float):
        self.seconds = max(1, int(seconds + 0.999))
        super().__init__("{} asked for a short pause. Try again in {} seconds.".format(label, self.seconds))


class Fact(NamedTuple):
    """One detail, with where it came from."""

    value: Any
    source: str
    url: str = ""
    credit: str = ""


class Named(NamedTuple):
    """A person, genre or country, with its identifier at the source when there is one."""

    name: str
    ref: str = ""


class Episode(NamedTuple):
    season: int
    number: int
    name: str = ""
    runtime: Optional[int] = None
    aired_on: Optional[str] = None


@dataclass
class Candidate:
    """A possible match: enough to tell similar titles apart, nothing more."""

    kind: str
    title: str
    year: Optional[int] = None
    original_title: str = ""
    documentary: bool = False
    directors: List[str] = field(default_factory=list)
    note: str = ""
    ids: Dict[str, str] = field(default_factory=dict)
    source: str = ""
    # What a file calls it, when that is one of its real names but not the title above.
    called: str = ""
    # Other names and release years, used to compare but never shown or stored.
    names: List[str] = field(default_factory=list)
    years: List[int] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        result = {
            "type": self.kind,
            "title": self.title,
            "year": self.year,
            "original_title": self.original_title,
            "documentary": self.documentary,
            "directors": self.directors,
            "note": self.note,
            "ids": self.ids,
            "source": self.source,
        }
        return dict(result, called=self.called) if self.called else result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Candidate":
        return cls(
            kind=data["type"],
            title=data["title"],
            year=data.get("year"),
            original_title=data.get("original_title") or "",
            documentary=bool(data.get("documentary")),
            directors=list(data.get("directors") or []),
            note=data.get("note") or "",
            ids=dict(data.get("ids") or {}),
            source=data.get("source") or "",
            called=data.get("called") or "",
        )


@dataclass
class Found:
    """Search results, plus a plain sentence for each source that could not answer."""

    candidates: List[Candidate] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)


@dataclass
class Wanted:
    """What a file or a person says about a title we would like to identify."""

    title: str
    year: Optional[int] = None
    kind: Optional[str] = None
    directors: List[str] = field(default_factory=list)
    ids: Dict[str, str] = field(default_factory=dict)
    names: List[str] = field(default_factory=list)


@dataclass
class Details:
    """Everything a source knows about one title."""

    kind: str
    ids: Dict[str, str] = field(default_factory=dict)
    facts: Dict[str, Fact] = field(default_factory=dict)
    # False when part of it could not be fetched just now and is worth another try.
    complete: bool = True


@dataclass
class Seed:
    """A director the owner rates highly, used to look for something new."""

    name: str
    ref: str
    title: str
    rating: int


@dataclass
class Suggestion:
    """Something new, with the seed that led to it. The reason must be true."""

    candidate: Candidate
    seed: Seed


class Origin(NamedTuple):
    """Who publishes the data and on what terms."""

    label: str
    url: str
    licence: str
    licence_url: str = ""


ORIGINS: Dict[str, Origin] = {
    "you": Origin("You", "", ""),
    "demo": Origin("Demo data", "", "Written for this demo"),
    "wikidata": Origin(
        "Wikidata", "https://www.wikidata.org/", "CC0", "https://creativecommons.org/publicdomain/zero/1.0/"
    ),
    "wikipedia": Origin(
        "Wikipedia", "https://www.wikipedia.org/", "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"
    ),
    "commons": Origin("Wikimedia Commons", "https://commons.wikimedia.org/", "Free licences, named with each image"),
    "tvmaze": Origin(
        "TVmaze", "https://www.tvmaze.com/", "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"
    ),
    "tmdb": Origin("TMDB", "https://www.themoviedb.org/", "TMDB API terms", "https://www.themoviedb.org/api-terms-of-use"),
}


class Source:
    """What the app expects from a source. Methods raise SourceError when it is unreachable.

    `patient` is for work in the background: it waits as long as the service asks. Without it
    the answer comes quickly or not at all, because someone is looking at the screen.
    """

    available = False
    # Where poster images may be fetched from.
    image_hosts: Tuple[str, ...] = ()

    def search(self, text: str, kind: Optional[str] = None, limit: int = 8) -> Found:
        """Look for titles by name."""
        raise SourceError("No film database is set up, so titles can only be added by hand.")

    def lookup(self, references: Sequence[ExternalId], patient: bool = False) -> Dict[ExternalId, Candidate]:
        """Identify titles by the identifiers other sites use for them."""
        raise SourceError("No film database is set up, so links cannot be looked up.")

    def propose(self, wanted: Sequence[Wanted], patient: bool = False) -> List[List[Candidate]]:
        """Possible matches for each wanted title, by name. Nothing is decided here."""
        return [[] for _ in wanted]

    def details(self, kind: str, ids: Dict[str, str], patient: bool = False) -> Optional[Details]:
        """Everything about one title, or None when the source does not have it."""
        return None

    def details_many(self, items: Sequence[Tuple[str, Dict[str, str]]]) -> List[Optional[Details]]:
        """The same for several titles, in as few requests as possible. Always patient."""
        return [self.details(kind, ids, patient=True) for kind, ids in items]

    def by_directors(self, seeds: Sequence[Seed], limit: int = 12) -> List[Suggestion]:
        """Films by the same directors, best known first."""
        raise SourceError("No film database is set up, so there is nothing to suggest from.")

    def image(self, url: str, small: bool = False) -> Optional[bytes]:
        """A poster. `small` is the version for a wall of many."""
        return None

    def tidy(self) -> None:
        """Called once a day, to throw away what is no longer needed."""

    def close(self) -> None:
        """Called at the end, to let go of files."""
