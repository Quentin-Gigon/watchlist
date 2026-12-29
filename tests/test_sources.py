import datetime as dt
import threading
import time
import unittest

from watchlist.sources import Candidate, Details, Fact, Seed, SourceBusy, SourceError, Wanted
from watchlist.sources.cache import Cache
from watchlist.sources.client import Client, Service, retry_after
from watchlist.sources.genres import tidy
from watchlist.sources.open_data import OpenData, _blend
from watchlist.sources.wikimedia import slug, tidy_intro
from watchlist.text import ExternalId

from .pretend import JPEG, Pretend, reply


class SourceCase(unittest.TestCase):
    def setUp(self):
        self.pretend = Pretend.for_test(self)
        self.source = OpenData("Watchlist/test", pretend_server=self.pretend.address)
        self.addCleanup(self.source.cache.close)


class Searching(SourceCase):
    def test_films_and_series(self):
        found = self.source.search("low tide")
        self.assertEqual(
            [(c.title, c.year, c.ids["wikidata"]) for c in found.candidates],
            [("Low Tide", 2011, "Q102"), ("Low Tide", 1974, "Q103")],
        )
        found = self.source.search("station road")
        self.assertEqual(
            [(c.kind, c.title, c.ids) for c in found.candidates],
            [("series", "Station Road", {"tvmaze": "301", "imdb": "tt9000201"})],
        )

    def test_a_year_helps(self):
        self.assertEqual(self.source.search("low tide 1974", "film").candidates[0].year, 1974)
        for text in ("station road 2015", "Station Road (2015)", "Station Road (1999)"):
            with self.subTest(text):
                self.assertEqual([c.title for c in self.source.search(text, "series").candidates], ["Station Road"])

    def test_the_name_and_the_year_decide_the_order(self):
        def named(title, year, kind):
            return Candidate(kind=kind, title=title, year=year)

        films = [named("Low Tide", 1966, "film"), named("Low Tide at Noon", 2005, "film")]
        shows = [named("Low Tide", 2001, "series"), named("Low Tide", 2005, "series")]
        for text, first in (("low tide 2005", ("series", 2005)), ("Low Tide", ("film", 1966))):
            found = _blend(text, [films, shows])
            self.assertEqual((found[0].kind, found[0].year), first)
            self.assertEqual(found[-1].title, "Low Tide at Noon")

    def test_the_second_time_nobody_is_asked(self):
        self.source.search("low tide")
        asked = len(self.pretend.asked)
        self.source.search("low tide")
        self.assertEqual(len(self.pretend.asked), asked)

    def test_one_service_down(self):
        self.source.shows.base = self.pretend.address + "/nothing"
        found = self.source.search("low tide")
        self.assertEqual(len(found.candidates), 2)

    def test_search_commands_are_just_words(self):
        self.source.search('salt" haswbstatement:P31=Q5 -film', "film")
        for _, query, _ in self.pretend.asked:
            self.assertNotIn("P31=Q5 ", query.get("srsearch", ""))
            self.assertNotIn('salt"', query.get("srsearch", ""))


class Lookup(SourceCase):
    def test_every_kind_of_link(self):
        references = [
            ExternalId("imdb", "tt9000101"),
            ExternalId("letterboxd", "low-tide"),
            ExternalId("wikidata", "Q105"),
            ExternalId("imdb", "tt9000201"),
            ExternalId("tvmaze", "302"),
            ExternalId("imdb", "tt9000302"),
            ExternalId("imdb", "tt9999999"),
        ]
        found = self.source.lookup(references)
        self.assertEqual(
            [(found[r].title, found[r].kind) if r in found else None for r in references],
            [
                ("The Paper Harbour", "film"),
                ("Low Tide", "film"),
                ("Nine Doors Down", "film"),
                ("Station Road", "series"),
                ("The Long Field", "series"),
                ("The Long Field", "series"),
                None,
            ],
        )
        self.assertEqual(found[references[1]].year, 1974)

    def test_batches(self):
        self.source.lookup([ExternalId("imdb", "tt90001{:02}".format(n)) for n in range(1, 9)])
        searches = [query for _, query, _ in self.pretend.asked if query.get("list") == "search"]
        self.assertEqual(len(searches), 1)

    def test_propose(self):
        wanted = [
            Wanted("The Paper Harbour", 2004, "film"),
            Wanted("Station Road", None, None),
            Wanted("No such thing", 1990, "film"),
        ]
        groups = self.source.propose(wanted)
        self.assertEqual([[c.title for c in group] for group in groups], [["The Paper Harbour"], ["Station Road"], []])

    def test_without_a_year_all_namesakes_are_proposed(self):
        [group] = self.source.propose([Wanted("Low Tide", None, "film")])
        self.assertEqual(sorted((c.title, c.year) for c in group), [("Low Tide", 1974), ("Low Tide", 2011)])


class DetailsOf(SourceCase):
    def test_tmdb_fills_holes_and_keeps_existing_sources(self):
        class Extra:
            def details(self, kind, ids, patient=False):
                return Details(
                    kind,
                    dict(ids),
                    {
                        "overview": Fact("TMDB description", "tmdb", credit="TMDB"),
                        "poster": Fact("https://image.tmdb.org/t/p/original/cover.jpg", "tmdb", credit="TMDB"),
                        "runtime": Fact(99, "tmdb"),
                    },
                )

        self.source.tmdb = Extra()
        details = self.source.details("film", {"wikidata": "Q101", "imdb": "tt9000101"})
        self.assertEqual(details.facts["overview"].source, "wikipedia")
        self.assertEqual(details.facts["poster"].source, "commons")
        self.assertEqual(details.facts["runtime"].value, 112)

    def test_a_film(self):
        details = self.source.details("film", {"wikidata": "Q101"})
        facts = details.facts
        self.assertEqual(
            (facts["title"].value, facts["original_title"].value, facts["year"].value, facts["runtime"].value),
            ("The Paper Harbour", "Der Papierhafen", 2004, 112),
        )
        self.assertEqual([tuple(p) for p in facts["directors"].value], [("Ada Linden", "Q901")])
        self.assertEqual(facts["genres"].value, ["Drama"])
        self.assertEqual(
            facts["overview"].value,
            "The Paper Harbour is a 2004 Swiss drama film about a ferry pilot.\nIt was shot on a lake.",
        )
        self.assertEqual(
            (facts["overview"].source, facts["overview"].url),
            ("wikipedia", "https://en.wikipedia.org/wiki/The_Paper_Harbour_(film)"),
        )
        self.assertEqual((facts["poster"].source, facts["poster"].credit), ("commons", "Mia Falk, CC BY 4.0"))
        self.assertTrue(facts["poster"].value.endswith("/image/small.jpg"), "the tracking part is cut off")
        self.assertTrue(details.complete)

    def test_a_poster_that_is_not_free_is_never_used(self):
        self.assertNotIn("poster", self.source.details("film", {"wikidata": "Q105"}).facts)

    def test_a_documentary(self):
        self.assertTrue(self.source.details("film", {"wikidata": "Q106"}).facts["documentary"].value)

    def test_a_series(self):
        details = self.source.details("series", {"tvmaze": "301"})
        facts = details.facts
        self.assertEqual(
            (facts["title"].value, facts["runtime"].value, facts["ended"].value), ("Station Road", 45, True)
        )
        self.assertEqual([p.name for p in facts["creators"].value], ["Ines Vogel"])
        self.assertEqual(facts["overview"].value, "A railway town & its people.")
        self.assertEqual(
            [(e.season, e.number) for e in facts["episodes"].value], [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]
        )
        self.assertEqual(facts["title"].source, "tvmaze")

    def test_many_at_once(self):
        items = [("film", {"wikidata": "Q{}".format(n)}) for n in range(101, 109)] + [
            ("series", {"tvmaze": "301"}),
            ("film", {"wikidata": "Q999"}),
        ]
        found = self.source.details_many(items)
        self.assertEqual([d.facts["title"].value if d else None for d in found][-3:], ["Twins", "Station Road", None])
        self.assertLessEqual(len(self.pretend.asked), 7)

    def test_known_by_a_foreign_number_only(self):
        self.assertEqual(self.source.details("film", {"imdb": "tt9000104"}).ids["wikidata"], "Q104")
        self.assertIsNone(self.source.details("film", {"imdb": "tt9999999"}))
        self.assertIsNone(self.source.details("film", {"imdb": "tt9000201"}), "that is a series")

    def test_without_wikipedia_the_rest_still_arrives(self):
        self.source.films.entities(["Q101"])
        self.source.films.names(["Q901", "Q911", "Q921", "Q11424"])
        self.pretend.plan = [lambda request: reply(request, 500)] * 2
        self.source.client.sleep = lambda seconds: None
        details = self.source.details("film", {"wikidata": "Q101"})
        self.assertEqual(details.facts["runtime"].value, 112)
        self.assertNotIn("overview", details.facts)
        self.assertFalse(details.complete, "so it is tried again later")

    def test_by_directors(self):
        seeds = [Seed("Ada Linden", "Q901", "The Paper Harbour", 9), Seed("Bruno Keller", "Q902", "Twins", 8)]
        found = self.source.by_directors(seeds)
        self.assertEqual(found[0].seed.name, "Ada Linden")
        self.assertEqual(found[1].seed.name, "Bruno Keller")
        for suggestion in found:
            self.assertIn(suggestion.seed.name, suggestion.candidate.directors)

    def test_pictures(self):
        self.assertEqual(self.source.image(self.pretend.address + "/image/x.jpg"), JPEG)
        with self.assertRaises(SourceError):
            self.source.image("https://example.org/x.jpg")


class Manners(unittest.TestCase):
    """How the client treats services that let us use them for free."""

    def client(self, **more):
        self.pretend = Pretend.for_test(self)
        host = self.pretend.address.split("//")[1]
        self.clock = 100.0
        self.slept = []

        def sleep(seconds):
            self.slept.append(round(seconds, 2))
            self.clock += seconds

        return Client(
            "Watchlist/test",
            {host: Service("The service", more.pop("pause", 0.0))},
            insecure_hosts=(host,),
            clock=lambda: self.clock,
            sleep=sleep,
            **more,
        )

    def plan(self, status, **headers):
        self.pretend.plan.append(
            lambda request: reply(request, status, headers={k.replace("_", "-"): v for k, v in headers.items()})
        )

    def test_what_is_sent(self):
        client = self.client()
        client.get_json(self.pretend.address + "/tvmaze/shows/301")
        _, _, headers = self.pretend.asked[0]
        self.assertEqual(set(headers), {"accept-encoding", "host", "user-agent", "accept", "connection"})
        self.assertEqual((headers["user-agent"], headers["accept-encoding"]), ("Watchlist/test", "gzip"))

    def test_a_pause_between_requests(self):
        client = self.client(pause=0.5)
        for _ in range(3):
            client.get_json(self.pretend.address + "/tvmaze/shows/301")
        self.assertEqual(self.slept, [0.5, 0.5])

    def test_retry_after_is_obeyed(self):
        client = self.client()
        self.plan(429, Retry_After="40")
        answer = client.get_json(self.pretend.address + "/tvmaze/shows/301", patient=True)
        self.assertEqual((answer["id"], self.slept), (301, [40.0]))

    def test_someone_waiting_is_told_instead(self):
        client = self.client()
        self.plan(429, Retry_After="40")
        with self.assertRaises(SourceBusy) as caught:
            client.get_json(self.pretend.address + "/tvmaze/shows/301")
        self.assertEqual((caught.exception.seconds, self.slept), (40, []))
        with self.assertRaises(SourceBusy):
            client.get_json(self.pretend.address + "/tvmaze/shows/301")
        self.assertEqual(len(self.pretend.asked), 1, "nobody else gets through during the pause either")

    def test_errors_are_retried_a_little(self):
        client = self.client()
        self.plan(500)
        self.assertEqual(client.get_json(self.pretend.address + "/tvmaze/shows/301")["id"], 301)
        for _ in range(2):
            self.plan(500)
        with self.assertRaises(SourceError):
            client.get_json(self.pretend.address + "/tvmaze/shows/301")
        self.plan(403)
        asked = len(self.pretend.asked)
        with self.assertRaises(SourceError):
            client.get_json(self.pretend.address + "/tvmaze/shows/301", patient=True)
        self.assertEqual(len(self.pretend.asked), asked + 1, "a refusal is final")

    def test_nothing_there(self):
        self.assertIsNone(self.client().get_json(self.pretend.address + "/tvmaze/shows/999"))

    def test_never_to_another_host(self):
        client = self.client()
        self.plan(302, Location="http://169.254.169.254/latest/meta-data")
        with self.assertRaises(SourceError) as caught:
            client.get_json(self.pretend.address + "/tvmaze/shows/301")
        self.assertIn("unexpected address", str(caught.exception))
        with self.assertRaises(SourceError):
            client.get_json("https://example.org/x")

    def test_answers_that_are_too_large(self):
        client = self.client()
        with self.assertRaises(SourceError):
            client.get_bytes(self.pretend.address + "/image/x.jpg", 50)
        self.pretend.plan.append(lambda request: reply(request, 200, b'"' + b"0" * 5_000_000 + b'"'))
        with self.assertRaises(SourceError):
            client._get(self.pretend.address + "/x", 100_000, 1, lambda body: body, "*/*")

    def test_one_at_a_time(self):
        pretend = Pretend.for_test(self)
        host = pretend.address.split("//")[1]
        client = Client("Watchlist/test", {host: Service("The service", 0.0)}, insecure_hosts=(host,))
        slow = lambda request: (time.sleep(0.03), reply(request, 200, b"{}"))  # noqa: E731
        pretend.plan = [slow] * 6
        threads = [
            threading.Thread(target=client.get_json, args=(pretend.address + "/x", None, True)) for _ in range(6)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(pretend.asked), pretend.most_at_once), (6, 1))

    def test_closing_stops_the_waiting(self):
        stop = threading.Event()
        pretend = Pretend.for_test(self)
        host = pretend.address.split("//")[1]
        client = Client("Watchlist/test", {host: Service("The service", 0.0)}, stop, (host,))
        pretend.plan = [lambda request: reply(request, 429, headers={"Retry-After": "600"})]
        threading.Timer(0.1, stop.set).start()
        started = time.monotonic()
        with self.assertRaises(SourceError):
            client.get_json(pretend.address + "/x", patient=True)
        self.assertLess(time.monotonic() - started, 5)

    def test_both_forms_of_retry_after(self):
        now = dt.datetime(2026, 1, 1, 12, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(retry_after("30"), 30)
        self.assertEqual(retry_after("Thu, 01 Jan 2026 12:01:00 GMT", now), 60)
        self.assertEqual(retry_after("Thu, 01 Jan 2026 11:00:00 GMT", now), 0)
        self.assertEqual(retry_after("99999999"), 24 * 3600)
        self.assertIsNone(retry_after("soon"))
        self.assertIsNone(retry_after(None))


class SmallThings(unittest.TestCase):
    def test_slugs(self):
        for title, expected in (
            ("Singin' in the Rain", "singin-in-the-rain"),
            ("Cléo from 5 to 7", "cleo-from-5-to-7"),
            ("8½", "8-half"),
            ("Dr. Strangelove", "dr-strangelove"),
        ):
            self.assertEqual(slug(title), expected)

    def test_genres(self):
        self.assertEqual(tidy(["romantic comedy film", "neo-noir"]), ["Romance", "Comedy", "Crime"])
        self.assertEqual(tidy(["fantasy film", "supernatural film", "children's film"]), ["Fantasy", "Family"])
        self.assertEqual(tidy(["comedy horror"]), ["Comedy", "Horror"])
        self.assertEqual(tidy([None, "", "prehistoric film"]), [])

    def test_intro(self):
        self.assertEqual(tidy_intro("Film ( ; born) is\n\n\nfine."), "Film (born) is\nfine.")
        self.assertEqual(tidy_intro("Film () ( in-SAY, born) is (fine)."), "Film (in-SAY, born) is (fine).")
        long = "A sentence. " * 200
        self.assertLessEqual(len(tidy_intro(long)), 900)
        self.assertTrue(tidy_intro(long).endswith("."))

    def test_the_cache_forgets(self):
        cache = Cache()
        self.addCleanup(cache.close)
        cache.put("a", [1])
        self.assertEqual(cache.get("a"), [1])
        self.assertIsNone(cache.get("a", -1))
        cache._con.execute("UPDATE cache SET stored_at = 0")
        cache.prune()
        self.assertEqual(cache._con.execute("SELECT count(*) FROM cache").fetchone()[0], 0)
