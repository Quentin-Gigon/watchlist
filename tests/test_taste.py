import datetime as dt

from watchlist import library, taste
from watchlist.sources import Details, Fact

from .support import AppCase

TODAY = dt.date(2026, 6, 15)


class TasteCase(AppCase):
    def add(
        self,
        title,
        added="2026-06-10",
        people=(),
        genres=(),
        countries=(),
        kind="film",
        minutes=100,
        year=1980,
        **fields,
    ):
        values = {
            "directors" if kind == "film" else "creators": list(people),
            "genres": list(genres),
            "countries": list(countries),
            "runtime": minutes,
            "year": year,
        }
        details = Details(kind, {}, {k: Fact(v, "demo") for k, v in values.items() if v})
        with self.app.db.write() as con:
            return library.add_title(con, dict(fields, title=title), None, details, added + "T00:00:00Z")["id"]

    def tonight(self, **wishes):
        with self.app.db.read() as con:
            return taste.tonight(con, today=TODAY, **wishes)

    def names(self, **wishes):
        return [entry["title"] for entry in self.tonight(**wishes)["picks"]]

    def reason(self, title, **wishes):
        return next(entry["reason"] for entry in self.tonight(**wishes)["picks"] if entry["title"] == title)


class Tonight(TasteCase):
    def test_an_empty_list(self):
        self.assertEqual(self.tonight()["notes"], ["Your want-to-watch list is empty."])

    def test_time(self):
        self.add("Short", minutes=80)
        self.add("Long", minutes=200)
        self.add("Series", kind="series", minutes=45)
        self.add("Unknown", minutes=None)
        result = self.tonight(minutes=90)
        self.assertEqual({entry["title"] for entry in result["picks"]}, {"Short", "Series"})
        self.assertIn("1 title has no known length, so it is left out.", result["notes"])

    def test_nothing_fits(self):
        self.add("Long", minutes=200)
        self.assertEqual(self.tonight(minutes=20)["notes"], ["Nothing on your list fits that."])

    def test_kind_genre_and_exclude(self):
        first = self.add("One", genres=["Drama"])
        self.add("Two", genres=["Comedy"])
        self.add("Three", kind="series", genres=["Drama"])
        self.assertEqual(set(self.names(genre="drama")), {"One", "Three"})
        self.assertEqual(self.names(genre="drama", kind="film"), ["One"])
        self.assertEqual(self.names(genre="drama", kind="film", exclude=[first]), [])

    def test_only_from_the_watchlist(self):
        self.add("Seen", status="watched")
        self.add("Gave up", status="dropped")
        self.assertEqual(self.names(), [])

    def test_few_ratings_are_admitted(self):
        self.add("One")
        self.add("Rated", rating=9)
        self.assertIn("You have rated 1 title", self.tonight()["notes"][0])

    def test_three_different_voices(self):
        for number in range(5):
            self.add("Same {}".format(number), people=["Ada Linden"])
        self.add("Other", people=["Bruno Keller"])
        self.add("Third", people=["Chiara Moss"])
        people = [entry["directors"][0] for entry in self.tonight()["picks"]]
        self.assertEqual(len(set(people)), 3)

    def test_steady_within_a_day(self):
        for number in range(20):
            self.add("Film {}".format(number))
        self.assertEqual(self.names(), self.names())

    def test_ratings_decide(self):
        for number in range(4):
            self.add("Loved {}".format(number), genres=["Mystery"], rating=10)
            self.add("Hated {}".format(number), genres=["Musical"], rating=2)
        for number in range(6):
            self.add("Musical {}".format(number), genres=["Musical"])
        self.add("Mystery", genres=["Mystery"])
        self.assertEqual(self.names()[0], "Mystery")


class Reasons(TasteCase):
    def test_same_director(self):
        self.add("Old one", people=["Ada Linden"], rating=9)
        self.add("New one", people=["Ada Linden"])
        self.assertEqual(self.reason("New one"), "You gave Old one 9. Same director.")

    def test_a_low_rating_is_no_reason(self):
        self.add("Old one", people=["Ada Linden"], rating=4)
        self.add("New one", people=["Ada Linden"])
        self.assertNotIn("Old one", self.reason("New one"))

    def test_same_creator_of_a_series(self):
        self.add("Old show", people=["Ines Vogel"], kind="series", rating=8)
        self.add("New show", people=["Ines Vogel"], kind="series")
        self.assertEqual(self.reason("New show"), "You gave Old show 8. Same creator.")

    def test_genre_average(self):
        for number, rating in enumerate((9, 8, 8)):
            self.add("Thriller {}".format(number), genres=["Thriller"], rating=rating, year=1950 + 10 * number)
        self.add("Weak 1", genres=["Comedy"], rating=4, year=2001)
        self.add("Weak 2", genres=["Comedy"], rating=5, year=2011)
        self.add("Candidate", genres=["Thriller"])
        self.assertEqual(self.reason("Candidate"), "Your 3 thriller titles average 8.3.")

    def test_country_average(self):
        for number in range(3):
            self.add("Yes {}".format(number), countries=["United States"], rating=9, year=1950 + 10 * number)
            self.add("No {}".format(number), countries=["France"], rating=4, year=1955 + 10 * number)
        self.add("Candidate", countries=["United States"], year=2015)
        self.assertEqual(self.reason("Candidate"), "Your 3 titles from the United States average 9.")

    def test_waiting_and_time(self):
        self.add("Waiting", added="2026-01-20")
        self.add("Fresh", minutes=95)
        self.assertEqual(self.reason("Waiting"), "On your list since January 2026.")
        self.assertEqual(self.reason("Fresh", minutes=120), "Fits, with 25 minutes to spare.")
        self.assertEqual(self.reason("Fresh"), "On your want-to-watch list.")


class Profile(TasteCase):
    def test_nothing_rated(self):
        with self.app.db.read() as con:
            result = taste.profile(con)
        self.assertEqual((result["rated"], result["average"]), (0, None))
        self.assertIn("Nothing is rated yet", result["note"])

    def test_groups(self):
        for title, rating, person in (
            ("A", 9, "Ada"),
            ("B", 8, "Ada"),
            ("C", 3, "Bo"),
            ("D", 4, "Bo"),
            ("E", 10, "Cy"),
        ):
            self.add(title, people=[person], rating=rating)
        with self.app.db.read() as con:
            result = taste.profile(con)
        self.assertEqual([row["name"] for row in result["director"]["rated_high"]], ["Ada"], "one title is not enough")
        self.assertEqual([row["name"] for row in result["director"]["rated_low"]], ["Bo"])
        self.assertEqual(result["director"]["rated_high"][0]["examples"], ["A (9)", "B (8)"])
        self.assertEqual(result["average"], 6.8)

    def test_continuing(self):
        self.add("Started", kind="series", status="watching")
        self.add("Not started", kind="series")
        with self.app.db.read() as con:
            self.assertEqual([entry["title"] for entry in taste.continuing(con)], ["Started"])
