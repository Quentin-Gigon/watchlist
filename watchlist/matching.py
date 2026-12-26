"""Deciding whether a title in a file is the same as one in the film database.

Three outcomes: matched, unsure, missing. Only a match that is clear on its own is ever
used without asking, and every decision comes with its reason.
"""

from __future__ import annotations

from dataclasses import replace
from typing import List, NamedTuple, Optional, Sequence, Tuple

from .sources import Candidate, Wanted
from .text import match_key

MATCHED = "matched"
UNSURE = "unsure"
MISSING = "missing"


class Verdict(NamedTuple):
    outcome: str
    candidates: List[Candidate]
    reason: str


def _same_name(want: Wanted, candidate: Candidate) -> bool:
    keys = {match_key(name) for name in [want.title] + want.names if name}
    names = [candidate.title, candidate.original_title] + candidate.names
    return any(name and match_key(name) in keys for name in names)


def _years_apart(want: Wanted, candidate: Candidate) -> Optional[int]:
    years = candidate.years or ([candidate.year] if candidate.year else [])
    if not want.year or not years:
        return None
    return min(abs(want.year - year) for year in years)


def same_people(ours: Sequence[str], theirs: Sequence[str]) -> Optional[bool]:
    """None when either side does not say."""
    if not ours or not theirs:
        return None
    left = {match_key(name) for name in ours}
    right = {match_key(name) for name in theirs}
    if left & right:
        return True
    # “Bong Joon Ho” and “Bong Joon-ho”, or family name first.
    if {_letters(name) for name in left} & {_letters(name) for name in right}:
        return True
    return any(_same_but_for_the_middle(one, other) for one in left for other in right)


def _letters(name: str) -> str:
    return "".join(sorted(name.replace(" ", "")))


def _same_but_for_the_middle(one: str, other: str) -> bool:
    """“Alejandro G. Iñárritu” and “Alejandro González Iñárritu”, or no middle name at all."""
    a, b = one.split(), other.split()
    if min(len(a), len(b)) < 2 or (a[0], a[-1]) != (b[0], b[-1]):
        return False
    short, long = sorted((" ".join(a[1:-1]), " ".join(b[1:-1])), key=len)
    return long.startswith(short)


def by_identifier(want: Wanted, candidate: Candidate, site: str) -> Verdict:
    """The file gives an identifier. It decides, unless name and year both say otherwise."""
    apart = _years_apart(want, candidate)
    named = not want.title or _same_name(want, candidate)
    if not named and (apart is None or apart > 1) and same_people(want.directors, candidate.directors) is not True:
        return Verdict(UNSURE, [candidate], "The {} number belongs to another name.".format(site))
    if want.kind and want.kind != candidate.kind:
        return Verdict(UNSURE, [candidate], "The file says {}, but this is a {}.".format(want.kind, candidate.kind))
    reason = "Same {} number.".format(site)
    if not named:
        reason += " The file says “{}”.".format(want.title)
    if apart:
        reason += " The file says {}.".format(want.year)
    return Verdict(MATCHED, [candidate], reason)


def by_name(want: Wanted, candidates: Sequence[Candidate]) -> Verdict:
    """Compare name, year and director with each candidate."""
    clear: List[Tuple[int, int, Candidate]] = []
    possible: List[Tuple[int, int, int, int, Candidate]] = []
    for position, candidate in enumerate(candidates):
        named = _same_name(want, candidate)
        apart = _years_apart(want, candidate)
        director = same_people(want.directors, candidate.directors)
        if named and director is not False and apart is not None and (apart <= 1 or (director and apart <= 3)):
            clear.append((0 if director else 1, apart, candidate))
        elif named and director and apart is None:
            clear.append((0, 1, candidate))
        possible.append(
            (
                0 if named else 1,
                0 if director else 1 if director is None else 2,
                5 if apart is None else apart,
                position,
                candidate,
            )
        )
    ordered = [entry[4] for entry in sorted(possible, key=lambda entry: entry[:4])]
    if clear:
        best = min(entry[:2] for entry in clear)
        winners = [entry[2] for entry in clear if entry[:2] == best]
        if len(winners) == 1:
            others = [c for c in ordered if c is not winners[0]]
            return Verdict(MATCHED, winners + others, _reason(want, winners[0]))
        told_by = "name and year" if want.year else "name, and the file has no year"
        return Verdict(UNSURE, ordered, "More than one title has this {}.".format(told_by))
    if not ordered:
        return Verdict(MISSING, [], "No title with this name was found.")
    if any(_same_name(want, c) for c in ordered):
        if want.directors and not any(
            _same_name(want, c) and same_people(want.directors, c.directors) is not False for c in ordered
        ):
            return Verdict(UNSURE, ordered, "Same name, but another director.")
        if want.year:
            return Verdict(UNSURE, ordered, "Same name, but another year.")
        return Verdict(UNSURE, ordered, "Same name, but the file has no year to check.")
    return Verdict(UNSURE, ordered, "No exact match. These come closest.")


def as_called(title: str, candidate: Candidate) -> Candidate:
    """People look for a film under the name they wrote down, as long as it is one of its names."""
    if title and match_key(title) != match_key(candidate.title) and _same_name(Wanted(title), candidate):
        return replace(candidate, called=title)
    return candidate


def _reason(want: Wanted, candidate: Candidate) -> str:
    parts = ["name"]
    apart = _years_apart(want, candidate)
    if apart == 0:
        parts.append("year")
    if same_people(want.directors, candidate.directors):
        parts.append("director")
    text = "Same " + (" and ".join(parts) if len(parts) < 3 else "name, year and director") + "."
    if apart:
        text += " The file says {}.".format(want.year)
    return text
