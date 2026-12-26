import datetime as dt

from watchlist import library
from watchlist.library import Ambiguous, Duplicate, Invalid, NotFound
from watchlist.sources import Details, Episode, Fact, Named

from .support import AppCase

TODAY = dt.date.today()


def day(offset):
    return (TODAY + dt.timedelta(days=offset)).isoformat()


class LibraryCase(AppCase):
    def add(self, title="Low Tide", ids=None, details=None, **fields):
        with self.app.db.write() as con:
            return library.add_title(con, dict(fields, title=title), ids, details)

    def update(self, title_id, **changes):
        with self.app.db.write() as con:
            return library.update_title(con, title_id, changes)[0]

    def get(self, title_id):
        with self.app.db.read() as con:
            return library.get_details(con, title_id)

    def find(self, **filters):
        with self.app.db.read() as con:
            return library.find_titles(con, filters)


class Adding(LibraryCase):
    def test_defaults(self):
        entry = self.add()
        self.assertEqual((entry["type"], entry["status"], entry["rating"]), ("film", "want_to_watch", None))

    def test_a_rating_or_date_means_watched(self):
        self.assertEqual(self.add("One", rating=7)["status"], "watched")
        self.assertEqual(self.add("Two", watched_on="2024-03-01")["status"], "watched")
        with self.assertRaises(Invalid):
            self.add("Three", rating=7, status="want_to_watch")

    def test_bad_values(self):
        for fields in (
            {"title": "  "},
            {"rating": 0},
            {"rating": 11},
            {"rating": 7.5},
            {"rating": True},
            {"status": "someday"},
            {"type": "game"},
            {"type": "film", "status": "watching"},
            {"watched_on": "2024-02-30"},
            {"watched_on": day(5)},
            {"link": "javascript:alert(1)"},
            {"year": 12},
            {"runtime": 0},
            {"colour": "red"},
        ):
            with self.subTest(fields), self.assertRaises(Invalid):
                self.add(**fields)
        self.assertEqual(self.find()["total"], 0)

    def test_duplicates(self):
        first = self.add("Low Tide", {"imdb": "tt9000102"}, year=2011)
        for title, ids, fields in (
            ("Another name", {"imdb": "tt9000102"}, {}),
            ("Low Tide", {}, {"year": 2011}),
            ("low tide", {}, {}),
        ):
            with self.subTest(title, ids=ids), self.assertRaises(Duplicate) as caught:
                self.add(title, ids, **fields)
            self.assertEqual(caught.exception.title["id"], first["id"])

    def test_same_name_but_another_work(self):
        self.add("Low Tide", {"imdb": "tt9000102"}, year=2011)
        self.add("Low Tide", {"imdb": "tt9000103"}, year=1974)
        self.add("Low Tide", year=2011, type="series")
        # Same name and year, but the identifiers say these are two films.
        self.add("Low Tide", {"imdb": "tt9000199"}, year=2011)
        self.assertEqual(self.find()["total"], 4)


class Details_(LibraryCase):
    def details(self, **facts):
        facts = {name: value if isinstance(value, Fact) else Fact(value, "wikidata") for name, value in facts.items()}
        return Details("film", {"wikidata": "Q102"}, facts)

    def test_the_owner_wins(self):
        entry = self.add("My name for it", year=1999, runtime=80)
        with self.app.db.write() as con:
            library.apply_details(
                con,
                entry["id"],
                self.details(title="Low Tide", year=2011, runtime=95, genres=["Drama"], overview="Text"),
            )
        entry = self.get(entry["id"])
        self.assertEqual((entry["title"], entry["year"], entry["runtime"]), ("My name for it", 1999, 80))
        self.assertEqual((entry["genres"], entry["overview"]), (["Drama"], "Text"))
        origin = {row["field"]: row["source"] for row in entry["sources"]}
        self.assertEqual((origin["title"], origin["genres"]), ("you", "wikidata"))

    def test_clearing_a_field_lets_the_source_fill_it_again(self):
        entry = self.add(runtime=80)
        self.update(entry["id"], runtime=None)
        with self.app.db.write() as con:
            library.apply_details(con, entry["id"], self.details(runtime=95))
        self.assertEqual(self.get(entry["id"])["runtime"], 95)

    def test_bad_details_are_ignored(self):
        entry = self.add()
        with self.app.db.write() as con:
            library.apply_details(
                con, entry["id"], self.details(year=99999, runtime=-3, poster="http://example.org/x.jpg", title="")
            )
        entry = self.get(entry["id"])
        self.assertEqual(
            (entry["title"], entry["year"], entry["runtime"], entry["poster"]), ("Low Tide", None, None, "")
        )

    def test_markup_is_stored_as_text(self):
        entry = self.add("<img src=x onerror=alert(1)>", note="<script>alert(1)</script>")
        self.assertEqual(entry["title"], "<img src=x onerror=alert(1)>")
        self.assertEqual(entry["note"], "<script>alert(1)</script>")


class Changing(LibraryCase):
    def test_rating_marks_as_watched(self):
        entry = self.add()
        entry = self.update(entry["id"], rating=8)
        self.assertEqual((entry["status"], entry["rating"]), ("watched", 8))
        entry = self.update(entry["id"], rating=None)
        self.assertEqual((entry["status"], entry["rating"]), ("watched", None))

    def test_rating_a_dropped_title_keeps_it_dropped(self):
        entry = self.add(status="dropped")
        self.assertEqual(self.update(entry["id"], rating=3)["status"], "dropped")

    def test_notes_say_what_changed(self):
        entry = self.add()
        with self.app.db.write() as con:
            _, notes = library.update_title(con, entry["id"], {"rating": 8, "note": "Good"})
        self.assertEqual(notes, ["status: want_to_watch -> watched", "rating: none -> 8", "note saved"])

    def test_unknown_title(self):
        with self.assertRaises(NotFound):
            self.update(99, rating=8)

    def test_remove_and_bring_back(self):
        entry = self.add("Station Road", {"tvmaze": "301"}, type="series", note="Keep me")
        with self.app.db.write() as con:
            library.set_seasons(con, entry["id"], [3, 2])
            library.set_seen(con, entry["id"], 1)
            library.remove_title(con, entry["id"])
        self.assertEqual(self.find()["total"], 0)
        self.assertEqual(self.rows("SELECT count(*) FROM seen_episodes"), [(0,)])
        with self.app.db.write() as con:
            back = library.bring_back(con, entry["id"])
        self.assertEqual((back["id"], back["note"], back["progress"]["seen"]), (entry["id"], "Keep me", 3))
        with self.app.db.read() as con:
            self.assertEqual(library.removed_titles(con), [])

    def test_bring_back_after_adding_again(self):
        entry = self.add(year=2011)
        with self.app.db.write() as con:
            library.remove_title(con, entry["id"])
        self.add(year=2011)
        with self.assertRaises(Duplicate), self.app.db.write() as con:
            library.bring_back(con, entry["id"])


class Episodes(LibraryCase):
    def series(self, *episodes, ended=True, **fields):
        details = Details(
            "series", {"tvmaze": "301"}, {"episodes": Fact(list(episodes), "tvmaze"), "ended": Fact(ended, "tvmaze")}
        )
        return self.add("Station Road", details=details, type="series", **fields)["id"]

    def tick(self, title_id, season, episodes=None, **more):
        with self.app.db.write() as con:
            return library.set_seen(con, title_id, season, episodes, **more)

    def test_ticking_moves_the_status_along(self):
        number = self.series(Episode(1, 1), Episode(1, 2), Episode(2, 1))
        entry, notes = self.tick(number, 1, [1])
        self.assertEqual((entry["status"], notes[0]), ("watching", "1 episode ticked"))
        self.assertEqual((entry["progress"]["next"]["season"], entry["progress"]["next"]["number"]), (1, 2))
        entry, notes = self.tick(number, 1)
        self.assertEqual(notes, ["1 episode ticked"])
        entry, _ = self.tick(number, 2, [1])
        self.assertEqual((entry["status"], entry["progress"]["next"]), ("watched", None))
        entry, notes = self.tick(number, 2, [1], seen=False)
        self.assertEqual((entry["status"], notes[0]), ("watching", "1 episode unticked"))

    def test_everything_up_to_here(self):
        number = self.series(Episode(0, 1), Episode(1, 1), Episode(1, 2), Episode(2, 1), Episode(2, 2))
        entry, notes = self.tick(number, 2, [1], through=True)
        self.assertEqual((entry["progress"]["seen"], notes[0]), (3, "3 episodes ticked"))
        self.assertFalse(self.get(number)["seasons"][-1]["episodes"][0]["seen"], "specials are left alone")

    def test_a_running_series(self):
        number = self.series(
            Episode(1, 1, aired_on=day(-10)),
            Episode(1, 2, aired_on=day(-3)),
            Episode(1, 3, aired_on=day(4)),
            ended=False,
        )
        entry, _ = self.tick(number, 1)
        self.assertEqual((entry["progress"]["seen"], entry["progress"]["aired"], entry["progress"]["total"]), (2, 2, 3))
        self.assertEqual((entry["status"], entry["progress"]["next"]["out"]), ("watching", False))

    def test_a_season_that_has_not_started(self):
        number = self.series(Episode(1, 1, aired_on=day(-10)), Episode(2, 1, aired_on=day(30)), ended=False)
        with self.assertRaises(Invalid):
            self.tick(number, 2)

    def test_next_carries_on_after_a_gap(self):
        number = self.series(*(Episode(1, n) for n in range(1, 6)))
        entry, _ = self.tick(number, 1, [3])
        self.assertEqual(entry["progress"]["next"]["number"], 4)
        entry, _ = self.tick(number, 1, [4, 5])
        self.assertEqual(entry["progress"]["next"]["number"], 1)

    def test_bad_input(self):
        number = self.series(Episode(1, 1))
        for season, episodes in ((None, None), (3, None), (1, [7]), (1, []), (1, ["x"]), (1, [True]), ("one", [1])):
            with self.subTest(season=season, episodes=episodes), self.assertRaises(Invalid):
                self.tick(number, season, episodes)
        film = self.add("A film")
        with self.assertRaises(Invalid):
            self.tick(film["id"], 1, [1])

    def test_without_an_episode_list(self):
        number = self.add("Unknown Show", type="series")["id"]
        with self.assertRaises(Invalid):
            self.tick(number, 1)
        entry, _ = self.tick(number, 1, [1, 2])
        self.assertEqual((entry["status"], entry["progress"]["seen"]), ("watching", 2))

    def test_a_new_episode_list_keeps_the_ticks(self):
        number = self.series(Episode(1, 1), Episode(1, 2))
        self.tick(number, 1, [1])
        details = Details("series", {}, {"episodes": Fact([Episode(1, 1), Episode(1, 2), Episode(1, 3)], "tvmaze")})
        with self.app.db.write() as con:
            library.apply_details(con, number, details)
        self.assertEqual((self.get(number)["progress"]["seen"], self.get(number)["progress"]["total"]), (1, 3))

    def test_a_watched_series_without_ticks_stays_as_it_is(self):
        number = self.series(Episode(1, 1), Episode(1, 2), status="watched")
        entry = self.get(number)
        self.assertEqual((entry["status"], entry["progress"]["seen"]), ("watched", 0))


class Finding(LibraryCase):
    def setUp(self):
        super().setUp()
        people = {"directors": [Named("Ada Linden", "Q901")]}
        self.add("The Paper Harbour", year=2004, runtime=112, genres=["Drama", "Romance"], rating=9, **people)
        self.add("Low Tide", year=2011, runtime=95, genres=["Comedy"], countries=["Switzerland"])
        self.add("100% Wool", documentary=True, original_title="Reine Wolle")
        self.add("Station Road", type="series", runtime=45, status="watched")

    def titles(self, **filters):
        return [entry["title"] for entry in self.find(**filters)["titles"]]

    def test_filters(self):
        for filters, expected in (
            ({"status": "want_to_watch"}, {"Low Tide", "100% Wool"}),
            ({"type": "series"}, {"Station Road"}),
            ({"documentary": True}, {"100% Wool"}),
            ({"genre": "drama"}, {"The Paper Harbour"}),
            ({"director": "linden"}, {"The Paper Harbour"}),
            ({"country": "switzerland"}, {"Low Tide"}),
            ({"text": "ada l"}, {"The Paper Harbour"}),
            ({"text": "Linden, the paper harbour (2004)"}, {"The Paper Harbour"}),
            ({"text": "paper tide"}, set()),
            ({"text": "2011"}, {"Low Tide"}),
            ({"text": "WOLLE"}, {"100% Wool"}),
            ({"text": "%"}, set()),
            ({"rated": False, "status": "watched"}, {"Station Road"}),
            ({"min_rating": 9}, {"The Paper Harbour"}),
        ):
            with self.subTest(filters):
                self.assertEqual(set(self.titles(**filters)), expected)

    def test_length_reports_what_it_cannot_judge(self):
        found = self.find(max_minutes=100)
        self.assertEqual({entry["title"] for entry in found["titles"]}, {"Low Tide", "Station Road"})
        self.assertEqual(found["unknown_length"], 1)

    def test_order_and_pages(self):
        self.assertEqual(self.titles(sort="title"), ["100% Wool", "Low Tide", "The Paper Harbour", "Station Road"])
        self.assertEqual(self.titles(sort="year")[:2], ["Low Tide", "The Paper Harbour"])
        self.assertEqual(self.titles(sort="title", limit=2, offset=2), ["The Paper Harbour", "Station Road"])
        with self.assertRaises(Invalid):
            self.titles(sort="title; DROP TABLE titles")

    def test_resolve_never_guesses(self):
        self.add("Low Tide", year=1974)
        with self.app.db.read() as con:
            with self.assertRaises(Ambiguous) as caught:
                library.resolve(con, title="low tide")
            self.assertEqual(len(caught.exception.matches), 2)
            self.assertEqual(library.resolve(con, title="low tide", year=1974)["year"], 1974)
            self.assertEqual(library.resolve(con, title="Reine Wolle")["title"], "100% Wool")
            with self.assertRaises(Ambiguous):
                library.resolve(con, title="Paper")
            with self.assertRaises(NotFound):
                library.resolve(con, title="Something else")

    def test_rating_queue(self):
        self.add("Another", status="watched")
        with self.app.db.read() as con:
            queue = library.rating_queue(con)
        self.assertEqual([entry["title"] for entry in queue], ["Another", "Station Road"])
        with self.app.db.write() as con:
            library.skip_rating(con, queue[0]["id"])
            self.assertEqual([entry["title"] for entry in library.rating_queue(con)], ["Station Road", "Another"])
            self.assertEqual(library.counts(con)["to_rate"], 2)
