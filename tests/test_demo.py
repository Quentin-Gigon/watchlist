import unittest

from watchlist import library
from watchlist.demo import CATALOGUE, LIST, DemoSource, fill
from watchlist.sources import Wanted

from .support import AppCase


class Catalogue(unittest.TestCase):
    def test_every_entry_is_complete(self):
        ids = [entry.wikidata for entry in CATALOGUE]
        self.assertEqual(len(ids), len(set(ids)))
        titles = {entry.title for entry in CATALOGUE}
        self.assertEqual({listed.title for listed in LIST} - titles, set())
        for entry in CATALOGUE:
            with self.subTest(entry.title):
                self.assertTrue(entry.year and entry.overview)

    def test_the_source(self):
        source = DemoSource()
        self.assertEqual(source.search("seven samurai").candidates[0].title, "Seven Samurai")
        self.assertEqual(source.search("nothing at all").candidates, [])
        groups = source.propose([Wanted("Psycho", 1960, "film"), Wanted("Nothing", 1990, "film")])
        self.assertEqual([len(group) > 0 for group in groups], [True, False])


class LookingUp(AppCase):
    settings = {"demo": True}

    def test_the_example_says_that_it_knows_little(self):
        for text in ("nothing at all", "https://www.imdb.com/title/tt9999999/"):
            with self.subTest(text):
                found = self.app.search(text)
                self.assertEqual(found["results"], [])
                self.assertIn("Without --demo", found["problems"][0])
        self.assertEqual(self.app.search("seven samurai")["problems"], [])
        self.assertIn("not a link", self.app.search("https://example.org/x")["problems"][0])


class Filled(AppCase):
    def test_the_list(self):
        fill(self.app)
        with self.app.db.read() as con:
            counts = library.counts(con)
            entries = library.find_titles(con, {"limit": 100})["titles"]
        self.assertEqual(counts["total"], len(LIST))
        self.assertTrue(all(counts["status"][status] for status in ("want_to_watch", "watching", "watched", "dropped")))
        self.assertGreaterEqual(counts["to_rate"], 1)
        self.assertTrue(all(entry["runtime"] and (entry["genres"] or entry["documentary"]) for entry in entries))
        self.assertEqual(len({entry["title"] for entry in entries}), len(LIST))
