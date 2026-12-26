"""What the owner likes, and what to watch tonight.

Everything here is plain arithmetic on the owner's own ratings and list. No AI, no
network. Each reason names the fact it rests on, and when there is too little to go on
the text says that instead.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .library import KINDS, Invalid, describe
from .text import match_key, number, plural

FEW_RATINGS = 5
# Averages over one or two titles say little, so small groups are pulled towards the overall mean.
PULL = 3
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def _rated(con: sqlite3.Connection) -> List[Dict[str, Any]]:
    return describe(con, con.execute("SELECT * FROM titles WHERE rating IS NOT NULL").fetchall())


def people(entry: Dict[str, Any]) -> List[str]:
    return list(entry["directors"]) + [name for name in entry["creators"] if name not in entry["directors"]]


def _groups(entry: Dict[str, Any]) -> Dict[str, List[str]]:
    return {
        "director": people(entry),
        "genre": entry["genres"],
        "country": entry["countries"],
        "decade": ["{}s".format(entry["year"] // 10 * 10)] if entry["year"] else [],
    }


class Taste:
    """Averages over everything rated so far."""

    def __init__(self, rated: Sequence[Dict[str, Any]]):
        self.count = len(rated)
        self.mean = sum(t["rating"] for t in rated) / self.count if rated else 0.0
        self.groups: Dict[str, Dict[str, List[Dict[str, Any]]]] = {
            "director": {},
            "genre": {},
            "country": {},
            "decade": {},
        }
        for title in rated:
            for group, names in _groups(title).items():
                for name in names:
                    self.groups[group].setdefault(name, []).append(title)

    @property
    def is_thin(self) -> bool:
        return self.count < FEW_RATINGS

    def average(self, group: str, name: str) -> Tuple[float, int]:
        titles = self.groups[group].get(name, [])
        return (sum(t["rating"] for t in titles) / len(titles) if titles else 0.0, len(titles))

    def lift(self, group: str, name: str) -> float:
        """How far above or below the overall mean this group sits, after the pull."""
        titles = self.groups[group].get(name, [])
        if not titles:
            return 0.0
        return sum(t["rating"] - self.mean for t in titles) / (len(titles) + PULL)

    def score(self, entry: Dict[str, Any]) -> float:
        total = 0.0
        for group, weight in (("director", 2.5), ("genre", 1.0), ("country", 0.6), ("decade", 0.4)):
            names = _groups(entry)[group]
            if names:
                total += weight * sum(self.lift(group, name) for name in names) / len(names)
        return total


def profile(con: sqlite3.Connection, minimum: int = 2, limit: int = 8) -> Dict[str, Any]:
    """Averages by director, genre, country and decade, highest and lowest first."""
    rated = _rated(con)
    taste = Taste(rated)
    spread = {str(n): 0 for n in range(1, 11)}
    for title in rated:
        spread[str(title["rating"])] += 1
    result: Dict[str, Any] = {
        "rated": taste.count,
        "average": round(taste.mean, 2) if rated else None,
        "ratings": spread,
    }
    for group in ("director", "genre", "country", "decade"):
        rows = []
        for name, titles in taste.groups[group].items():
            if len(titles) < minimum:
                continue
            best = sorted(titles, key=lambda t: (-t["rating"], match_key(t["title"])))
            rows.append(
                {
                    "name": name,
                    "titles": len(titles),
                    "average": round(taste.average(group, name)[0], 2),
                    "lift": taste.lift(group, name),
                    "examples": ["{} ({})".format(t["title"], t["rating"]) for t in best[:3]],
                }
            )
        rows.sort(key=lambda r: (-r["lift"], r["name"]))
        above = [r for r in rows if r["lift"] > 0][:limit]
        below = [r for r in reversed(rows) if r["lift"] < 0][:limit]
        for row in rows:
            row.pop("lift")
        result[group] = {"rated_high": above, "rated_low": below}
    if taste.is_thin:
        result["note"] = few_ratings_note(taste.count)
    return result


def few_ratings_note(count: int) -> str:
    if not count:
        return "Nothing is rated yet, so there is no taste to go by."
    return "Only {} so far, which is too few to say much about taste.".format(plural(count, "rating"))


def _since(added_at: str, today: dt.date) -> Optional[str]:
    try:
        added = dt.date.fromisoformat(added_at[:10])
    except ValueError:
        return None
    if (today - added).days < 45:
        return None
    return "{} {}".format(MONTHS[added.month - 1], added.year)


def _group_phrase(group: str, name: str, count: int) -> str:
    if group == "genre":
        return "Your {} {} titles".format(count, name.lower())
    if group == "decade" or re.search(r"\b(?:United|Republic|Union|Islands|Netherlands|Philippines)\b", name):
        name = "the " + name
    return "Your {} titles from {}".format(count, name)


def why(entry: Dict[str, Any], taste: Taste, minutes: Optional[int], today: dt.date) -> str:
    """The strongest true reason to watch this one."""
    for person in people(entry):
        titles = taste.groups["director"].get(person, [])
        if not titles:
            continue
        best = max(titles, key=lambda t: (t["rating"], t["year"] or 0))
        if best["rating"] >= 7 and best["rating"] >= taste.mean:
            role = "director" if person in entry["directors"] and person in best["directors"] else "creator"
            if person not in entry["creators"] and person not in entry["directors"]:
                continue
            return "You gave {} {}. Same {}.".format(best["title"], best["rating"], role)
    options = []
    for group in ("genre", "country", "decade"):
        for name in _groups(entry)[group]:
            average, count = taste.average(group, name)
            if count >= 3 and average >= 6.5 and average >= taste.mean + 0.3:
                options.append((taste.lift(group, name), group, name, average, count))
    if options:
        _, group, name, average, count = max(options)
        return "{} average {}.".format(_group_phrase(group, name, count), number(average))
    since = _since(entry["added_at"], today)
    if since:
        return "On your list since {}.".format(since)
    if minutes and entry["runtime"] and entry["type"] == "film" and entry["runtime"] <= minutes:
        spare = minutes - entry["runtime"]
        return "Fits, with {} to spare.".format(plural(spare, "minute")) if spare else "Fits your time exactly."
    return "On your want-to-watch list."


def _shuffle(entry: Dict[str, Any], day: dt.date) -> float:
    """A steady little push per title and day, so the picks change daily but not on every visit."""
    digest = hashlib.sha256("{}:{}".format(day.isoformat(), entry["id"]).encode()).digest()
    return int.from_bytes(digest[:4], "big") / 2**32


def tonight(
    con: sqlite3.Connection,
    minutes: Optional[int] = None,
    kind: Optional[str] = None,
    genre: Optional[str] = None,
    documentary: Optional[bool] = None,
    exclude: Sequence[int] = (),
    limit: int = 3,
    today: Optional[dt.date] = None,
) -> Dict[str, Any]:
    """Pick from the want-to-watch list what suits the time, the mood and past ratings."""
    today = today or dt.date.today()
    if kind and kind not in KINDS:
        raise Invalid("The type must be film or series.")
    if minutes is not None and not 1 <= minutes <= 60000:
        raise Invalid("The time available must be a number of minutes.")
    everything = describe(con, con.execute("SELECT * FROM titles WHERE status = 'want_to_watch'").fetchall())
    wanted = [
        t
        for t in everything
        if (not kind or t["type"] == kind)
        and (documentary is None or t["documentary"] == documentary)
        and (not genre or match_key(genre) in (match_key(g) for g in t["genres"]))
    ]
    fitting = [t for t in wanted if minutes is None or (t["runtime"] and t["runtime"] <= minutes)]
    unknown = len([t for t in wanted if minutes is not None and not t["runtime"]])

    taste = Taste(_rated(con))
    oldest = {t["id"]: i for i, t in enumerate(sorted(fitting, key=lambda t: (t["added_at"], t["id"])))}
    ranked = sorted(
        fitting,
        key=lambda t: (
            -(
                (0.0 if taste.is_thin else taste.score(t))
                + 0.9 * _shuffle(t, today)
                # The longer something has waited, the more it deserves a turn.
                + 0.3 * (1 - oldest[t["id"]] / len(fitting))
            ),
            t["id"],
        ),
    )
    left = [t for t in ranked if t["id"] not in set(exclude)]
    picks: List[Dict[str, Any]] = []
    for title in left:
        names = set(people(title))
        # Three different voices beat three films by one director.
        if len(left) > limit and any(names & set(people(p)) for p in picks):
            continue
        picks.append(title)
        if len(picks) == limit:
            break
    for title in left:
        if len(picks) >= limit:
            break
        if title not in picks:
            picks.append(title)
    for title in picks:
        title["reason"] = why(title, taste, minutes, today)

    notes = []
    if not everything:
        notes.append("Your want-to-watch list is empty.")
    elif not fitting:
        notes.append("Nothing on your list fits that.")
    elif not picks:
        notes.append("That was everything that fits.")
    if unknown and len(fitting) < limit:
        notes.append(
            "{} no known length, so {} left out.".format(
                plural(unknown, "title has", "titles have"), "it is" if unknown == 1 else "they are"
            )
        )
    if picks and taste.is_thin:
        notes.append(
            "You have rated {}, so these go by length and time on the list. Rate more for picks that fit your taste.".format(
                plural(taste.count, "title") if taste.count else "nothing yet"
            )
        )
    return {
        "picks": picks,
        "fitting": len(fitting),
        "remaining": max(0, len(left) - len(picks)),
        "unknown_length": unknown,
        "notes": notes,
    }


def continuing(con: sqlite3.Connection, limit: int = 6) -> List[Dict[str, Any]]:
    """Series under way with an episode ready to watch, most recent first."""
    rows = con.execute(
        "SELECT * FROM titles WHERE status = 'watching' AND kind = 'series' ORDER BY updated_at DESC, id DESC"
    ).fetchall()
    ready = [
        t for t in describe(con, rows) if not t["progress"] or not t["progress"]["next"] or t["progress"]["next"]["out"]
    ]
    return ready[:limit]
