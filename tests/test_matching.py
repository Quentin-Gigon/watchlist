import unittest

from watchlist.matching import UNSURE, by_name, same_people
from watchlist.sources import Candidate, Wanted


class People(unittest.TestCase):
    def test_one_person_written_differently(self):
        for one, other in (
            ("Bong Joon Ho", "Bong Joon-ho"),
            ("Kurosawa Akira", "Akira Kurosawa"),
            ("Alejandro G. Iñárritu", "Alejandro González Iñárritu"),
            ("Anatoly Ivanov", "Anatoly K. Ivanov"),
        ):
            with self.subTest(one):
                self.assertTrue(same_people([one], ["Someone Else", other]))
                self.assertTrue(same_people([other], [one]))

    def test_two_people(self):
        for one, other in (
            ("Paul Thomas Anderson", "Paul W. S. Anderson"),
            ("Kim Ki-young", "Kim Dong-young"),
            ("Joel Coen", "Ethan Coen"),
        ):
            with self.subTest(one):
                self.assertFalse(same_people([one], [other]))

    def test_nothing_to_compare(self):
        self.assertIsNone(same_people([], ["Akira Kurosawa"]))


class Names(unittest.TestCase):
    def test_two_films_by_one_director(self):
        films = [Candidate("film", "Corner Shop", year, directors=["Ana Lindt"]) for year in (1997, 2007)]
        self.assertEqual(by_name(Wanted("Corner Shop", 2007), films).candidates[0], films[1])
        verdict = by_name(Wanted("Corner Shop", directors=["Ana Lindt"]), films)
        self.assertEqual(
            (verdict.outcome, verdict.reason), (UNSURE, "More than one title has this name, and the file has no year.")
        )
