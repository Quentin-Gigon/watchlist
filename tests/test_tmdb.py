import unittest

from watchlist.sources.cache import Cache
from watchlist.sources.tmdb import TMDB


class FakeClient:
    def __init__(self):
        self.calls = []
        self.answers = {}

    def get_json(self, url, params=None, patient=False, headers=None):
        self.calls.append((url, params, patient, headers))
        return self.answers.get(url)


class TMDBTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.cache = Cache()
        self.addCleanup(self.cache.close)
        self.source = TMDB(self.client, self.cache, "test-token")

    def test_movie_details_use_exact_tmdb_id_and_map_metadata(self):
        url = "https://api.themoviedb.org/3/movie/42"
        self.client.answers[url] = {
            "id": 42,
            "title": "The Paper Harbour",
            "original_title": "Der Papierhafen",
            "release_date": "2004-02-10",
            "runtime": 112,
            "overview": "A ferry pilot.",
            "poster_path": "/paper.jpg",
            "genres": [{"name": "Drama"}],
        }
        details = self.source.details("film", {"tmdb_film": "42", "wikidata": "Q101"})

        self.assertEqual(details.ids["tmdb_film"], "42")
        self.assertEqual(details.facts["year"].value, 2004)
        self.assertEqual(details.facts["runtime"].value, 112)
        self.assertEqual(details.facts["genres"].value, ["Drama"])
        self.assertEqual(details.facts["poster"].value, "https://image.tmdb.org/t/p/original/paper.jpg")
        self.assertEqual(details.facts["poster"].credit, "TMDB")
        self.assertEqual(self.client.calls[0][3]["Authorization"], "Bearer test-token")

    def test_imdb_id_is_resolved_with_tmdb_find_endpoint(self):
        find_url = "https://api.themoviedb.org/3/find/tt9000101"
        movie_url = "https://api.themoviedb.org/3/movie/42"
        self.client.answers[find_url] = {"movie_results": [{"id": 42}]}
        self.client.answers[movie_url] = {"id": 42, "title": "The Paper Harbour"}

        details = self.source.details("film", {"imdb": "tt9000101"})

        self.assertEqual(details.ids["tmdb_film"], "42")
        self.assertEqual([call[0] for call in self.client.calls], [find_url, movie_url])

    def test_wrong_kind_or_unknown_id_does_not_guess_by_name(self):
        self.assertIsNone(self.source.details("series", {"tmdb_film": "42"}))
        self.assertIsNone(self.source.details("film", {"imdb": "not-an-imdb-id"}))
        self.assertEqual(self.client.calls, [])

    def test_api_answers_are_cached_for_sixty_days(self):
        url = "https://api.themoviedb.org/3/movie/42"
        self.client.answers[url] = {"id": 42, "title": "The Paper Harbour"}
        self.source.details("film", {"tmdb_film": "42"})
        self.source.details("film", {"tmdb_film": "42"})
        self.assertEqual(len(self.client.calls), 1)


if __name__ == "__main__":
    unittest.main()
