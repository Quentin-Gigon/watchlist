"""One short set of genres, whatever the source calls them.

Wikidata alone has hundreds ("neo-noir", "buddy cop film", "comedy horror"). For choosing
something to watch, about twenty are enough.
"""

from __future__ import annotations

import re
from typing import Iterable, List

_RULES = (
    (r"romantic comed|rom-?com", ("Romance", "Comedy")),
    (r"tragi-?comed|dramedy", ("Comedy", "Drama")),
    (r"science[- ]fiction|sci-?fi|cyberpunk|dystopia|space opera", ("Science fiction",)),
    (r"comed|parody|satir|slapstick|mockumentary|farce|spoof", ("Comedy",)),
    (r"drama(?!tic)", ("Drama",)),
    (r"crime|gangster|heist|mafia|police|detective|\bnoir\b|giallo|prison|legal", ("Crime",)),
    (r"thriller|suspense|\bspy\b|espionage", ("Thriller",)),
    # "Supernatural" and "monster" say nothing by themselves: My Neighbor Totoro has both.
    (r"horror|slasher|zombie|vampire", ("Horror",)),
    (r"mystery|whodunit|detective|giallo", ("Mystery",)),
    (r"action|martial arts|superhero|wuxia|samurai", ("Action",)),
    (r"adventure|swashbuckler|survival", ("Adventure",)),
    (r"fantasy|fairy ?tale|sword-and-sorcery", ("Fantasy",)),
    (r"animat|anime|cartoon", ("Animation",)),
    (r"romance|romantic(?! comed)|love story", ("Romance",)),
    (r"\bwar\b|anti-war", ("War",)),
    (r"\bwestern\b", ("Western",)),
    (r"musical", ("Musical",)),
    (r"\bmusic\b|concert|(?<!space )\bopera\b|rockumentary", ("Music",)),
    (r"biograph|biopic", ("Biography",)),
    (r"histor|period|costume|peplum", ("History",)),
    (r"\bsports?\b|boxing", ("Sport",)),
    (r"family|child", ("Family",)),
    (r"nature|wildlife", ("Nature",)),
)
_COMPILED = [(re.compile(pattern, re.I), names) for pattern, names in _RULES]
# "Prehistoric" and similar words should not count as history.
_NOT_A_GENRE = re.compile(r"prehistor|film directed by|film in this|film adaptation|natural horror", re.I)

ALL = sorted({name for _, names in _RULES for name in names})


def tidy(labels: Iterable[str]) -> List[str]:
    """The genres that a list of source labels comes down to, in the same order."""
    result: List[str] = []
    for label in labels:
        text = str(label or "")
        if _NOT_A_GENRE.search(text):
            text = "horror" if "horror" in text.lower() else ""
        for pattern, names in _COMPILED:
            if pattern.search(text):
                result.extend(name for name in names if name not in result)
    return result


def is_documentary(labels: Iterable[str]) -> bool:
    return any(re.search(r"\bdocumentary\b", str(label or ""), re.I) for label in labels)
