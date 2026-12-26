"""An example list for `--demo`, with a film database that works without a network.

The titles are well known, the descriptions were written for this file and the ratings are
made up. Nothing here is kept after the server stops.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import library
from .app import App
from .sources import Candidate, Details, Episode, Fact, Found, Named, Seed, Source, Suggestion, Wanted
from .text import ExternalId, match_key, split_year


class Entry(NamedTuple):
    title: str
    year: int
    minutes: int
    genres: str
    people: str
    countries: str
    wikidata: str
    imdb: str
    overview: str
    original: str = ""
    kind: str = "film"
    documentary: bool = False
    # Episode names per season. A bare number means that many episodes without names.
    seasons: Tuple[Any, ...] = ()

    @property
    def ids(self) -> Dict[str, str]:
        return {"wikidata": self.wikidata, "imdb": self.imdb}


def _split(text: str) -> List[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


CATALOGUE = (
    Entry(
        "The Third Man", 1949, 104, "Thriller, Mystery, Crime", "Carol Reed", "United Kingdom", "Q271830", "tt0041959",
        "A writer of cheap westerns arrives in divided Vienna to meet an old friend, and is just in time for the "
        "funeral. The witnesses do not agree on how many men carried the body.",
    ),
    Entry(
        "Spirited Away", 2001, 125, "Animation, Fantasy, Family", "Hayao Miyazaki", "Japan", "Q155653", "tt0245429",
        "A ten-year-old has to work in a bathhouse for spirits to free her parents, who have been turned into pigs.",
        original="千と千尋の神隠し",
    ),
    Entry(
        "Singin' in the Rain", 1952, 103, "Musical, Comedy, Romance", "Gene Kelly, Stanley Donen", "United States",
        "Q309153", "tt0045152",
        "Hollywood learns to talk, and a silent film star learns that his leading lady should not.",
    ),
    Entry(
        "Rear Window", 1954, 112, "Thriller, Mystery", "Alfred Hitchcock", "United States", "Q34414", "tt0047396",
        "Stuck at home with a broken leg, a photographer watches his neighbours across the courtyard and becomes "
        "sure that one of them has killed his wife.",
    ),
    Entry(
        "Some Like It Hot", 1959, 120, "Comedy, Romance, Crime", "Billy Wilder", "United States", "Q190086",
        "tt0053291",
        "Two musicians witness a gangland killing and leave town in the only band that is hiring: one for women.",
    ),
    Entry(
        "Casablanca", 1942, 102, "Drama, Romance, War", "Michael Curtiz", "United States", "Q132689", "tt0034583",
        "An American who claims to stick his neck out for nobody runs a bar in wartime Morocco. Then the woman who "
        "left him in Paris walks in with her husband.",
    ),
    Entry(
        "Back to the Future", 1985, 115, "Science fiction, Comedy, Adventure", "Robert Zemeckis", "United States",
        "Q91540", "tt0088763",
        "A teenager lands thirty years in the past and has to make his own parents fall in love.",
    ),
    Entry(
        "Man with a Movie Camera", 1929, 68, "", "Dziga Vertov", "Soviet Union", "Q829250", "tt0019760",
        "A day in the life of Soviet cities, with no actors, no story and every trick a camera could do.",
        original="Человек с киноаппаратом", documentary=True,
    ),
    Entry(
        "The Wizard of Oz", 1939, 98, "Musical, Fantasy, Family", "Victor Fleming", "United States", "Q193695",
        "tt0032138",
        "A tornado carries a farm girl from grey Kansas to a land in full colour. She would like to go home.",
    ),
    Entry(
        "The General", 1926, 75, "Comedy, War, Romance", "Buster Keaton, Clyde Bruckman", "United States", "Q850159",
        "tt0017925",
        "A railway engineer loses his locomotive to enemy spies and goes after it alone, by handcar, bicycle and "
        "borrowed engine.",
    ),
    Entry(
        "Vertigo", 1958, 128, "Mystery, Thriller, Romance", "Alfred Hitchcock", "United States", "Q202548",
        "tt0052357",
        "A former detective who fears heights is hired to follow a woman through San Francisco, and cannot stop.",
    ),
    Entry(
        "Paddington 2", 2017, 103, "Family, Comedy, Adventure", "Paul King", "United Kingdom, France", "Q27590871",
        "tt4468740",
        "A bear saves up for a pop-up book, is sent to prison for stealing it, and improves the food there.",
    ),
    Entry(
        "The Apartment", 1960, 125, "Comedy, Romance, Drama", "Billy Wilder", "United States", "Q270510", "tt0053604",
        "An office clerk gets ahead by lending his flat to his bosses for their affairs, until it is the lift "
        "operator he likes who comes to visit.",
    ),
    Entry(
        "North by Northwest", 1959, 136, "Thriller, Adventure, Mystery", "Alfred Hitchcock", "United States",
        "Q223139", "tt0053125",
        "An advertising man is mistaken for a spy who does not exist, and chased across America for it.",
    ),
    Entry(
        "My Neighbor Totoro", 1988, 86, "Animation, Fantasy, Family", "Hayao Miyazaki", "Japan", "Q39571",
        "tt0096283",
        "Two sisters move to the country while their mother is ill, and find that the forest is lived in.",
        original="となりのトトロ",
    ),
    Entry(
        "Cléo from 5 to 7", 1962, 90, "Drama", "Agnès Varda", "France, Italy", "Q1199628", "tt0055852",
        "A singer walks through Paris for ninety minutes while she waits for the result of a medical test.",
        original="Cléo de 5 à 7",
    ),
    Entry(
        "The Red Shoes", 1948, 133, "Drama, Musical, Romance", "Michael Powell, Emeric Pressburger",
        "United Kingdom", "Q625780", "tt0040725",
        "A young dancer has to choose between the man she loves and the impresario who made her a star.",
    ),
    Entry(
        "Koyaanisqatsi", 1982, 87, "", "Godfrey Reggio", "United States", "Q1127828", "tt0085809",
        "Deserts, clouds, motorways and crowds, slowed down and sped up to music by Philip Glass. Not a word is said.",
        documentary=True,
    ),
    Entry(
        "Sunset Boulevard", 1950, 110, "Drama, Crime", "Billy Wilder", "United States", "Q193570", "tt0043014",
        "A broke screenwriter moves in with a forgotten star of the silent screen. He tells the story from the pool.",
    ),
    Entry(
        "Wings of Desire", 1987, 128, "Fantasy, Drama, Romance", "Wim Wenders", "Germany, France", "Q156911",
        "tt0093191",
        "Two angels listen to the thoughts of divided Berlin. One of them would like to taste coffee.",
        original="Der Himmel über Berlin",
    ),
    Entry(
        "Bicycle Thieves", 1948, 90, "Drama", "Vittorio De Sica", "Italy", "Q172837", "tt0040522",
        "A man needs his bicycle to keep his job. It is stolen on the first day, and he and his son search Rome for it.",
        original="Ladri di biciclette",
    ),
    Entry(
        "Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb", 1964, 93, "Comedy, War",
        "Stanley Kubrick", "United Kingdom, United States", "Q105702", "tt0057012",
        "One general goes mad and sends the bombers. The people who could call them back sit around a very large table.",
    ),
    Entry(
        "M", 1931, 117, "Thriller, Crime, Drama", "Fritz Lang", "Germany", "Q127021", "tt0022100",
        "Berlin hunts a child murderer. The police get in the way of organised crime, so the criminals start their "
        "own search.",
    ),
    Entry(
        "Cleopatra", 1963, 241, "Drama, History, Romance", "Joseph L. Mankiewicz", "United States, United Kingdom",
        "Q4430", "tt0056937",
        "The queen of Egypt, two Roman generals and four hours of sets that nearly sank a studio.",
    ),
    Entry(
        "Fawlty Towers", 1975, 30, "Comedy", "John Cleese, Connie Booth", "United Kingdom", "Q212731", "tt0072500",
        "The rudest hotel owner in Torquay does his best to keep guests out of the way of his hotel.",
        kind="series",
        seasons=(
            ("A Touch of Class", "The Builders", "The Wedding Party", "The Hotel Inspectors", "Gourmet Night",
             "The Germans"),
            ("Communication Problems", "The Psychiatrist", "Waldorf Salad", "The Kipper and the Corpse",
             "The Anniversary", "Basil the Rat"),
        ),
    ),
    Entry(
        "Planet Earth", 2006, 60, "Nature", "", "United Kingdom", "Q377165", "tt0795176",
        "The planet one habitat at a time, from the poles to the deep sea, filmed over five years.",
        kind="series", documentary=True,
        seasons=(
            ("From Pole to Pole", "Mountains", "Fresh Water", "Caves", "Deserts", "Ice Worlds", "Great Plains",
             "Jungles", "Shallow Seas", "Seasonal Forests", "Ocean Deep"),
        ),
    ),
    Entry(
        "Twin Peaks", 1990, 50, "Crime, Mystery, Drama", "Mark Frost, David Lynch", "United States", "Q2085",
        "tt0098936",
        "An FBI agent comes to a small logging town to find out who killed the homecoming queen, and stays for the pie.",
        kind="series", seasons=(8, 22, 18),
    ),
    Entry(
        "The Prisoner", 1967, 50, "Drama, Science fiction, Mystery", "Patrick McGoohan, George Markstein",
        "United Kingdom", "Q714753", "tt0061287",
        "A secret agent resigns and wakes up in a pretty village that nobody may leave, where he is a number.",
        kind="series",
        seasons=(
            ("Arrival", "The Chimes of Big Ben", "A. B. and C.", "Free for All", "The Schizoid Man", "The General",
             "Many Happy Returns", "Dance of the Dead", "Checkmate", "Hammer Into Anvil", "It's Your Funeral",
             "A Change of Mind", "Do Not Forsake Me Oh My Darling", "Living in Harmony", "The Girl Who Was Death",
             "Once Upon a Time", "Fall Out"),
        ),
    ),
    # From here on: not in the example list, but found by search and “Something new”.
    Entry(
        "Psycho", 1960, 109, "Horror, Thriller", "Alfred Hitchcock", "United States", "Q163038", "tt0054215",
        "A secretary on the run with stolen money stops for the night at a motel with no other guests.",
    ),
    Entry(
        "Princess Mononoke", 1997, 128, "Animation, Fantasy, Action", "Hayao Miyazaki", "Japan", "Q186572",
        "tt0119698",
        "A cursed prince is caught between an ironworks and the gods of the forest it is eating.",
        original="もののけ姫",
    ),
    Entry(
        "Double Indemnity", 1944, 107, "Crime, Drama", "Billy Wilder", "United States", "Q478209", "tt0036775",
        "An insurance salesman and a client's wife plan the perfect claim.",
    ),
    Entry(
        "The Fallen Idol", 1948, 95, "Drama, Mystery", "Carol Reed", "United Kingdom", "Q2349200", "tt0040338",
        "A diplomat's young son lies to protect the butler he adores, which makes everything worse.",
    ),
    Entry(
        "Charade", 1963, 113, "Comedy, Mystery, Romance", "Stanley Donen", "United States", "Q496266", "tt0056923",
        "A widow in Paris is followed by four men who want her husband's money. One of them is charming.",
    ),
    Entry(
        "Notorious", 1946, 102, "Thriller, Romance, Drama", "Alfred Hitchcock", "United States", "Q587419",
        "tt0038787",
        "A woman is asked to spy on her father's friends in Rio, by the man she would rather have dinner with.",
    ),
    Entry(
        "Kiki's Delivery Service", 1989, 103, "Animation, Fantasy, Family", "Hayao Miyazaki", "Japan", "Q196602",
        "tt0097814",
        "A thirteen-year-old witch moves to the city with her cat and starts a delivery business by broom.",
        original="魔女の宅急便",
    ),
    Entry(
        "Ace in the Hole", 1951, 111, "Drama, Crime", "Billy Wilder", "United States", "Q1545826", "tt0043338",
        "A reporter finds a man trapped in a cave and sees no reason to hurry the rescue.",
    ),
    Entry(
        "Odd Man Out", 1947, 111, "Drama, Crime", "Carol Reed", "United Kingdom", "Q778772", "tt0039677",
        "A wounded man on the run crosses a city in one night, and everyone he meets has to decide what to do with him.",
    ),
    Entry(
        "Rope", 1948, 80, "Thriller, Crime", "Alfred Hitchcock", "United States", "Q109564", "tt0040746",
        "Two students give a party around a chest with a body in it, to see whether anyone is clever enough.",
    ),
    Entry(
        "Citizen Kane", 1941, 119, "Drama, Mystery", "Orson Welles", "United States", "Q24815", "tt0033467",
        "A newspaper owner dies with one word on his lips, and a reporter asks everyone he knew what it meant.",
    ),
    Entry(
        "Tokyo Story", 1953, 136, "Drama", "Yasujirō Ozu", "Japan", "Q26060", "tt0046438",
        "An old couple visit their grown children in the city, who are all rather busy.",
        original="東京物語",
    ),
    Entry(
        "Seven Samurai", 1954, 207, "Action, Drama, Adventure", "Akira Kurosawa", "Japan", "Q189540", "tt0047478",
        "A poor village hires seven fighters to defend its harvest, and can only pay them in rice.",
        original="七人の侍",
    ),
    Entry(
        "The 400 Blows", 1959, 99, "Drama", "François Truffaut", "France", "Q162331", "tt0053198",
        "A Parisian boy skips school, steals a typewriter and keeps running.",
        original="Les Quatre Cents Coups",
    ),
    Entry(
        "8½", 1963, 138, "Drama, Fantasy, Comedy", "Federico Fellini", "Italy, France", "Q12018", "tt0056801",
        "A famous director has a cast, a set and a deadline, and no film.",
        original="Otto e mezzo",
    ),
    Entry(
        "City Lights", 1931, 87, "Comedy, Romance, Drama", "Charlie Chaplin", "United States", "Q238211", "tt0021749",
        "A tramp falls for a blind flower seller, who takes him for a millionaire. He does what he can.",
    ),
)  # fmt: skip


class Listed(NamedTuple):
    title: str
    status: str
    added: int  # days ago
    rating: Optional[int] = None
    watched: Optional[int] = None  # days ago
    note: str = ""
    # How many episodes are ticked, from the start.
    seen: int = 0


LIST = (
    Listed("The Third Man", "watched", 320, 9, 18, "The zither stays in your head for days."),
    Listed("Spirited Away", "watched", 318, 10, 96),
    Listed("Singin' in the Rain", "watched", 317, 9, 210),
    Listed("Rear Window", "watched", 315, 9, 41),
    Listed("Some Like It Hot", "watched", 300, 8, 150),
    Listed("Casablanca", "watched", 290, 8, 262),
    Listed("Back to the Future", "watched", 280, 8, 133),
    Listed("Man with a Movie Camera", "watched", 260, 8, 74),
    Listed("The Wizard of Oz", "watched", 255, 6, 240),
    Listed("Fawlty Towers", "watched", 250, 9, 60, seen=12),
    Listed("The General", "watched", 200),
    Listed("Vertigo", "watched", 190),
    Listed("Paddington 2", "watched", 24),
    Listed("Planet Earth", "watching", 120, seen=4),
    Listed("Twin Peaks", "watching", 80, seen=11),
    Listed("The Apartment", "want_to_watch", 230),
    Listed("North by Northwest", "want_to_watch", 215),
    Listed("Cléo from 5 to 7", "want_to_watch", 170),
    Listed("Bicycle Thieves", "want_to_watch", 160),
    Listed("The Red Shoes", "want_to_watch", 140),
    Listed("M", "want_to_watch", 110),
    Listed("Koyaanisqatsi", "want_to_watch", 90),
    Listed("Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb", "want_to_watch", 66),
    Listed("Sunset Boulevard", "want_to_watch", 52),
    Listed("The Prisoner", "want_to_watch", 30),
    Listed("My Neighbor Totoro", "want_to_watch", 12),
    Listed("Wings of Desire", "want_to_watch", 3),
    Listed("Cleopatra", "dropped", 270, note="Gave up when the second half began."),
)


def _candidate(entry: Entry) -> Candidate:
    people = _split(entry.people)
    return Candidate(
        kind=entry.kind,
        title=entry.title,
        year=entry.year,
        original_title=entry.original,
        documentary=entry.documentary,
        directors=people if entry.kind == "film" else [],
        note="" if entry.kind == "film" else ", ".join(people),
        ids=dict(entry.ids),
        source="demo",
    )


def _episodes(entry: Entry) -> List[Episode]:
    result = []
    for season, names in enumerate(entry.seasons, 1):
        for number, name in enumerate([""] * names if isinstance(names, int) else names, 1):
            result.append(Episode(season, number, name, entry.minutes))
    return result


def _details(entry: Entry) -> Details:
    people = [Named(name, name) for name in _split(entry.people)]
    values = {
        "title": entry.title,
        "original_title": entry.original,
        "year": entry.year,
        "documentary": entry.documentary,
        "runtime": entry.minutes,
        "overview": entry.overview,
        "genres": _split(entry.genres),
        "directors" if entry.kind == "film" else "creators": people,
        "countries": _split(entry.countries),
    }
    if entry.kind == "series":
        values.update(episodes=_episodes(entry), ended=True)
    facts = {name: Fact(value, "demo") for name, value in values.items() if value not in ("", [])}
    return Details(entry.kind, dict(entry.ids), facts)


class DemoSource(Source):
    """The catalogue above, with the same behaviour as the real thing."""

    available = True

    def search(self, text: str, kind: Optional[str] = None, limit: int = 8) -> Found:
        key = match_key(split_year(text)[0])
        found = [
            entry
            for entry in CATALOGUE
            if (not kind or entry.kind == kind)
            and any(key in match_key(name) for name in (entry.title, entry.original, entry.people) if name)
        ]
        found.sort(key=lambda entry: not match_key(entry.title).startswith(key))
        return Found([_candidate(entry) for entry in found[:limit]])

    def lookup(self, references: Sequence[ExternalId], patient: bool = False) -> Dict[ExternalId, Candidate]:
        return {
            reference: _candidate(entry)
            for reference in references
            for entry in CATALOGUE
            if entry.ids.get(reference.scheme) == reference.value
        }

    def propose(self, wanted: Sequence[Wanted], patient: bool = False) -> List[List[Candidate]]:
        return [self.search(want.title, want.kind).candidates if match_key(want.title) else [] for want in wanted]

    def details(self, kind: str, ids: Dict[str, str], patient: bool = False) -> Optional[Details]:
        for entry in CATALOGUE:
            if any(entry.ids.get(scheme) == value for scheme, value in ids.items()):
                return _details(entry)
        return None

    def by_directors(self, seeds: Sequence[Seed], limit: int = 12) -> List[Suggestion]:
        result = []
        for entry in CATALOGUE:
            seed = next((seed for seed in seeds if seed.name in _split(entry.people)), None)
            if seed and entry.kind == "film":
                result.append(Suggestion(_candidate(entry), seed))
        return result[:limit]


def fill(app: App) -> None:
    """Put the example list into an empty database. Dates are relative, so it never looks old."""
    today = dt.date.today()
    entries = {entry.title: entry for entry in CATALOGUE}

    def ago(days: int) -> str:
        return (today - dt.timedelta(days=days)).isoformat()

    with app.db.write() as con:
        for listed in LIST:
            entry = entries[listed.title]
            fields: Dict[str, Any] = {"status": listed.status, "rating": listed.rating, "note": listed.note}
            if listed.watched:
                fields["watched_on"] = ago(listed.watched)
            added_at = "{}T20:00:00Z".format(ago(listed.added))
            title = library.add_title(con, fields, entry.ids, _details(entry), added_at)
            con.executemany(
                "INSERT INTO seen_episodes (title_id, season, number, seen_at) VALUES (?, ?, ?, ?)",
                [(title["id"], e.season, e.number, added_at) for e in _episodes(entry)[: listed.seen]],
            )
