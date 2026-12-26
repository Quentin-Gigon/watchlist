"""An import from file to list: match in the background, show a preview, then save.

Rows live in the database until the import is finished, so matching carries on after a
restart and the preview can be left and picked up again.
"""

from __future__ import annotations

import datetime as dt
import json
import secrets
import sqlite3
from typing import Any, Dict, Optional, Sequence

from . import matching
from .db import Database, now
from .importers import Parsed
from .library import (
    Duplicate,
    Invalid,
    NotFound,
    add_title,
    check_fields,
    find_existing,
    get_title,
    update_title,
)
from .sources import Candidate, Details, Fact, Source, Wanted
from .text import ExternalId, plural

BATCH = 20
KEEP_DAYS = 14
PRESENT = "present"
WAITING = "waiting"
SITE_NAMES = {
    "imdb": "IMDb",
    "tmdb_film": "TMDB",
    "tmdb_series": "TMDB",
    "letterboxd": "Letterboxd",
    "wikidata": "Wikidata",
    "tvmaze": "TVmaze",
}
_FORWARD = {"want_to_watch": 0, "watching": 1, "watched": 2, "dropped": 2}


def start(con: sqlite3.Connection, parsed: Parsed) -> str:
    """Store the rows of a file. Only one import is open at a time."""
    con.execute("DELETE FROM imports WHERE state != 'done'")
    import_id = secrets.token_hex(8)
    con.execute(
        "INSERT INTO imports (id, created_at, format, state, message) VALUES (?, ?, ?, 'matching', ?)",
        (import_id, now(), parsed.format, json.dumps({"notes": parsed.notes}, ensure_ascii=False)),
    )
    con.executemany(
        "INSERT INTO import_rows (import_id, position, data) VALUES (?, ?, ?)",
        [
            (import_id, position, json.dumps(row.as_dict(), ensure_ascii=False))
            for position, row in enumerate(parsed.rows)
        ],
    )
    return import_id


def _header(con: sqlite3.Connection, import_id: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM imports WHERE id = ?", (import_id,)).fetchone()
    if not row:
        raise NotFound("That import is no longer there. Choose the file again.")
    return row


def summary(con: sqlite3.Connection, import_id: str) -> Dict[str, Any]:
    head = _header(con, import_id)
    outcomes = {name: 0 for name in (WAITING, matching.MATCHED, matching.UNSURE, matching.MISSING, PRESENT)}
    for row in con.execute(
        "SELECT outcome, count(*) AS n FROM import_rows WHERE import_id = ? GROUP BY outcome", (import_id,)
    ):
        outcomes[row["outcome"]] = row["n"]
    message = json.loads(head["message"] or "{}")
    return {
        "id": head["id"],
        "format": head["format"],
        "state": head["state"],
        "total": sum(outcomes.values()),
        "outcomes": outcomes,
        "notes": message.get("notes", []),
        "result": message.get("result"),
    }


def current(con: sqlite3.Connection) -> Optional[Dict[str, Any]]:
    """The import that is still open, if there is one."""
    row = con.execute("SELECT id FROM imports WHERE state != 'done' ORDER BY created_at DESC LIMIT 1").fetchone()
    return summary(con, row["id"]) if row else None


def view(con: sqlite3.Connection, import_id: str) -> Dict[str, Any]:
    """Everything the preview shows."""
    result = summary(con, import_id)
    rows = []
    for row in con.execute("SELECT * FROM import_rows WHERE import_id = ? ORDER BY position", (import_id,)):
        data = json.loads(row["data"])
        rows.append(
            {
                "position": row["position"],
                "title": data["title"],
                "year": data["year"],
                "directors": data["directors"],
                "type": data["kind"],
                "status": data["status"],
                "rating": data["rating"],
                "watched_on": data["watched_on"],
                "ids": data["ids"],
                "outcome": row["outcome"],
                "reason": row["reason"],
                "candidates": json.loads(row["candidates"]),
                "choice": _choice(row),
                "title_id": row["title_id"],
            }
        )
    result["rows"] = rows
    return result


def _choice(row: sqlite3.Row) -> Any:
    """What happens with a row: a candidate number, 'manual' or 'skip'."""
    if row["choice"] is not None:
        return json.loads(row["choice"])
    if row["outcome"] == matching.MATCHED:
        return 0
    return "add" if row["outcome"] == PRESENT else "skip"


def choose(con: sqlite3.Connection, import_id: str, position: int, choice: Any) -> None:
    if _header(con, import_id)["state"] != "ready":
        raise Invalid("Wait until every title has been looked up.")
    row = con.execute(
        "SELECT * FROM import_rows WHERE import_id = ? AND position = ?", (import_id, position)
    ).fetchone()
    if not row:
        raise NotFound("That row is not part of the import.")
    if isinstance(choice, bool) or not (
        choice in ("skip", "manual")
        or (choice == "add" and row["outcome"] == PRESENT)
        or (isinstance(choice, int) and 0 <= choice < len(json.loads(row["candidates"])))
    ):
        raise Invalid("Choose one of the suggestions, “skip” or “manual”.")
    if choice == "manual" and not json.loads(row["data"])["title"]:
        raise Invalid("This row has no title, so it cannot be added by hand.")
    con.execute(
        "UPDATE import_rows SET choice = ? WHERE import_id = ? AND position = ?",
        (json.dumps(choice), import_id, position),
    )


def discard(con: sqlite3.Connection, import_id: str) -> None:
    con.execute("DELETE FROM imports WHERE id = ?", (import_id,))


def forget_old(con: sqlite3.Connection) -> None:
    limit = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP_DAYS)
    con.execute("DELETE FROM imports WHERE created_at < ?", (limit.strftime("%Y-%m-%dT%H:%M:%SZ"),))


# Matching


def _wanted(data: Dict[str, Any]) -> Wanted:
    return Wanted(data["title"], data["year"], data["kind"], data["directors"], data["ids"])


def match_some(database: Database, source: Source) -> bool:
    """Look up the next few rows of the open import. False when there is nothing left to do."""
    with database.read() as con:
        open_import = con.execute("SELECT id FROM imports WHERE state = 'matching' LIMIT 1").fetchone()
        if not open_import:
            return False
        import_id = open_import["id"]
        rows = {
            row["position"]: json.loads(row["data"])
            for row in con.execute(
                "SELECT position, data FROM import_rows WHERE import_id = ? AND outcome = 'waiting' "
                "ORDER BY position LIMIT ?",
                (import_id, BATCH),
            )
        }
        present = {position: _already_there(con, data) for position, data in rows.items()}
    verdicts: Dict[int, matching.Verdict] = {}
    todo = [(position, data) for position, data in rows.items() if not present[position]]

    references = {position: ExternalId(*next(iter(data["ids"].items()))) for position, data in todo if data["ids"]}
    found = source.lookup(list(references.values()), patient=True) if references else {}
    for position, data in todo:
        reference = references.get(position)
        candidate = found.get(reference) if reference else None
        if reference and candidate:
            verdicts[position] = matching.by_identifier(_wanted(data), candidate, SITE_NAMES[reference.scheme])
    rest = [(position, _wanted(data)) for position, data in todo if position not in verdicts]
    named = [(position, want) for position, want in rest if want.title]
    for (position, want), candidates in zip(named, source.propose([want for _, want in named], patient=True)):
        verdicts[position] = matching.by_name(want, candidates)
    for position, _ in rest:
        verdicts.setdefault(position, matching.Verdict(matching.MISSING, [], "No title with this number was found."))

    with database.write() as con:
        # The import may have been cancelled in the meantime.
        if not con.execute("SELECT 1 FROM imports WHERE id = ?", (import_id,)).fetchone():
            return True
        for position, title_id in present.items():
            if title_id:
                _save(con, import_id, position, PRESENT, "Already in your list.", [], title_id)
        for position, verdict in verdicts.items():
            title_id = None
            outcome, candidates, reason = verdict
            if outcome == matching.MATCHED:
                best = candidates[0]
                candidates = [matching.as_called(rows[position]["title"], best)] + candidates[1:]
                title_id = find_existing(con, best.kind, best.title, best.year, best.ids)
                if title_id:
                    outcome, reason = PRESENT, "Already in your list."
            _save(con, import_id, position, outcome, reason, candidates[:6], title_id)
        left = con.execute(
            "SELECT count(*) FROM import_rows WHERE import_id = ? AND outcome = 'waiting'", (import_id,)
        ).fetchone()[0]
        if not left:
            con.execute("UPDATE imports SET state = 'ready' WHERE id = ?", (import_id,))
    return True


def _already_there(con: sqlite3.Connection, data: Dict[str, Any]) -> Optional[int]:
    """Only what is certain: the same identifier, or the same name, year and (if known) director."""
    for kind in [data["kind"]] if data["kind"] else ["film", "series"]:
        title_id = find_existing(con, kind, data["title"], data["year"], data["ids"])
        if title_id:
            entry = get_title(con, title_id)
            if any(entry["ids"].get(scheme) == value for scheme, value in data["ids"].items()):
                return title_id
            same = matching.same_people(data["directors"], entry["directors"])
            if data["year"]:
                certain = entry["year"] == data["year"] and same is not False
            else:
                # Without a year the director decides, or both sides know nothing but the name.
                name_only = not (data["directors"] or entry["directors"] or entry["year"])
                certain = (same or name_only) and _only_one_named(con, title_id)
            if certain:
                return title_id
    return None


def _only_one_named(con: sqlite3.Connection, title_id: int) -> bool:
    count = con.execute(
        "SELECT count(*) FROM titles AS t JOIN titles AS other USING (match_key, kind) WHERE t.id = ?", (title_id,)
    ).fetchone()[0]
    return bool(count == 1)


def _save(
    con: sqlite3.Connection,
    import_id: str,
    position: int,
    outcome: str,
    reason: str,
    candidates: Sequence[Candidate],
    title_id: Optional[int],
) -> None:
    con.execute(
        "UPDATE import_rows SET outcome = ?, reason = ?, candidates = ?, title_id = ? "
        "WHERE import_id = ? AND position = ?",
        (
            outcome,
            reason,
            json.dumps([c.as_dict() for c in candidates], ensure_ascii=False),
            title_id,
            import_id,
            position,
        ),
    )


# Saving


def commit(con: sqlite3.Connection, import_id: str) -> Dict[str, Any]:
    """Add the chosen titles. Existing titles only gain what they did not have yet."""
    if _header(con, import_id)["state"] != "ready":
        raise Invalid("Wait until every title has been looked up.")
    result: Dict[str, Any] = {"added": 0, "by_hand": 0, "updated": 0, "unchanged": 0, "left_out": []}
    for row in con.execute("SELECT * FROM import_rows WHERE import_id = ? ORDER BY position", (import_id,)).fetchall():
        data, choice = json.loads(row["data"]), _choice(row)
        if choice == "skip":
            result["left_out"].append({"title": data["title"], "year": data["year"], "reason": row["reason"]})
            continue
        if row["outcome"] == PRESENT and row["title_id"]:
            exists = con.execute("SELECT 1 FROM titles WHERE id = ?", (row["title_id"],)).fetchone()
            if exists:
                result["updated" if _merge(con, row["title_id"], data) else "unchanged"] += 1
                continue
        candidates = [Candidate.from_dict(c) for c in json.loads(row["candidates"])]
        picked = (
            candidates[choice] if isinstance(choice, int) else candidates[0] if choice == "add" and candidates else None
        )
        try:
            title_id = _add(con, data, picked)
            result["added" if picked else "by_hand"] += 1
        except Duplicate as duplicate:
            # Two rows for one title, or a title added since the preview.
            title_id = duplicate.title["id"]
            result["updated" if _merge(con, title_id, data) else "unchanged"] += 1
        con.execute(
            "UPDATE import_rows SET title_id = ? WHERE import_id = ? AND position = ?",
            (title_id, import_id, row["position"]),
        )
    message = json.loads(_header(con, import_id)["message"] or "{}")
    message["result"] = result
    con.execute(
        "UPDATE imports SET state = 'done', message = ? WHERE id = ?",
        (json.dumps(message, ensure_ascii=False), import_id),
    )
    return result


def _owner_fields(data: Dict[str, Any]) -> Dict[str, Any]:
    names = ("status", "rating", "watched_on", "note", "link")
    fields = {name: data[name] for name in names if data.get(name) not in (None, "")}
    try:
        check_fields(fields)
    except Invalid:
        # For example a watched date in the future. The title still counts.
        fields.pop("watched_on", None)
    return fields


def _add(con: sqlite3.Connection, data: Dict[str, Any], picked: Optional[Candidate]) -> int:
    fields = _owner_fields(data)
    added_at = "{}T00:00:00Z".format(data["added_on"]) if data.get("added_on") else None
    if picked:
        details = from_candidate(picked)
        if picked.kind == "film" and fields.get("status") == "watching":
            fields["status"] = "want_to_watch"
        if data.get("documentary"):
            fields["documentary"] = True
        if picked.called:
            fields["title"] = picked.called
        # The file fills in what the film database does not say.
        fields.update((name, data[name]) for name in ("year", "directors") if data[name] and not getattr(picked, name))
        ids = {scheme: value for scheme, value in data["ids"].items() if scheme not in picked.ids}
        return int(add_title(con, dict(fields, type=picked.kind), ids, details, added_at)["id"])
    kind = data["kind"] or "film"
    fields.update(type=kind, title=data["title"])
    for name in ("year", "directors", "documentary"):
        if data.get(name):
            fields[name] = data[name]
    if kind == "film" and fields.get("status") == "watching":
        fields["status"] = "want_to_watch"
    return int(add_title(con, fields, data["ids"], None, added_at)["id"])


def from_candidate(candidate: Candidate) -> Details:
    """What is known before the full details arrive."""
    values = {
        "title": candidate.title,
        "year": candidate.year,
        "original_title": candidate.original_title,
        "documentary": candidate.documentary,
        "directors": candidate.directors,
    }
    facts = {name: Fact(value, candidate.source) for name, value in values.items() if value not in (None, "", [])}
    return Details(candidate.kind, dict(candidate.ids), facts, complete=False)


def _merge(con: sqlite3.Connection, title_id: int, data: Dict[str, Any]) -> bool:
    """Fill gaps only. A rating, date or note that is already there is never replaced."""
    entry = get_title(con, title_id)
    fields = _owner_fields(data)
    status = fields.pop("status", "want_to_watch")
    changes = {name: value for name, value in fields.items() if entry[name] in (None, "")}
    if _FORWARD[status] > _FORWARD[entry["status"]] and not (status == "watching" and entry["type"] == "film"):
        changes["status"] = status
    if entry["status"] == "dropped":
        changes.pop("status", None)
    if not changes:
        return False
    update_title(con, title_id, changes)
    return True


def describe_result(result: Dict[str, Any]) -> str:
    """One plain sentence about a finished import."""
    parts = [plural(result["added"], "title") + " added"]
    if result["by_hand"]:
        parts.append("{} added without details".format(result["by_hand"]))
    if result["updated"]:
        parts.append("{} updated".format(result["updated"]))
    if result["unchanged"]:
        parts.append("{} already there".format(result["unchanged"]))
    if result["left_out"]:
        parts.append("{} left out".format(len(result["left_out"])))
    return ", ".join(parts) + "."
