import unittest

from watchlist.text import (
    ExternalId,
    clean_line,
    clean_link,
    clean_text,
    match_key,
    number,
    parse_date,
    parse_json,
    parse_reference,
    parse_year,
    plural,
    split_year,
    whole_number,
)


class MatchKey(unittest.TestCase):
    def test_same_title_written_differently(self):
        for one, other in (
            ("The Third Man", "Third Man, The"),
            ("Amélie", "Amelie"),
            ("Singin’ in the Rain", "Singin' In The Rain"),
            ("Fast & Slow", "Fast and Slow"),
            ("Smultronstället", "SMULTRONSTÄLLET"),
            ("Spider-Man", "Spider Man"),
            ("8½", "8 1/2"),
            ("L'Avventura", "Avventura, L'"),
            ("Sherlock Jr.", "Sherlock, Jr"),
        ):
            with self.subTest(one):
                self.assertEqual(match_key(one), match_key(other))

    def test_different_titles_stay_apart(self):
        for one, other in (("M", "MM"), ("Alien", "Aliens"), ("Paddington", "Paddington 2"), ("A", "The")):
            with self.subTest(one):
                self.assertNotEqual(match_key(one), match_key(other))

    def test_never_empty(self):
        self.assertEqual(match_key("!!!"), "!!!")
        self.assertEqual(match_key("The"), "the")
        self.assertTrue(match_key("千と千尋の神隠し"))


class Cleaning(unittest.TestCase):
    def test_line(self):
        self.assertEqual(clean_line("  Two\n words\x00\u2028 "), "Two words")
        self.assertEqual(clean_line("x" * 500), "x" * 300)
        self.assertEqual(clean_line(None), "")

    def test_text_keeps_line_breaks(self):
        self.assertEqual(clean_text("one\r\ntwo\x07\n"), "one\ntwo")

    def test_links(self):
        self.assertEqual(clean_link("https://example.org/a?b=c#d"), "https://example.org/a?b=c#d")
        self.assertEqual(clean_link(""), "")
        for bad in (
            "javascript:alert(1)",
            "data:text/html,x",
            "//example.org",
            "https://",
            "https://a b.org",
            'https://example.org/"onclick=',
            "https://example.org/<script>",
            "ftp://example.org",
            "https://example.org/" + "x" * 3000,
            "https://[broken",
        ):
            with self.subTest(bad[:40]):
                self.assertIsNone(clean_link(bad))

    def test_dates_and_years(self):
        self.assertEqual(parse_date("2024-02-29"), "2024-02-29")
        for bad in ("2023-02-29", "24-01-01", "2024-1-1", "yesterday", None, "2024-01-01T00:00", "0024-01-01"):
            with self.subTest(bad):
                self.assertIsNone(parse_date(bad))
        self.assertEqual(parse_year("1994-05-12"), 1994)
        self.assertIsNone(parse_year("19945"))
        self.assertIsNone(parse_year("1066"))

    def test_a_year_at_the_end(self):
        for text, expected in (
            ("Heat 1995", ("Heat", 1995)),
            ("Heat (1995)", ("Heat", 1995)),
            ("Blade Runner 2049", ("Blade Runner", 2049)),
            ("1917", ("1917", None)),
            ("(2012)", ("(2012)", None)),
            ("Apollo 13", ("Apollo 13", None)),
            ("Zone12000", ("Zone12000", None)),
            ("", ("", None)),
        ):
            with self.subTest(text):
                self.assertEqual(split_year(text), expected)

    def test_numbers(self):
        self.assertEqual([number(8.0), number(7.25), number(7.24)], ["8", "7.3", "7.2"])
        self.assertEqual(
            [plural(1, "film"), plural(0, "film"), plural(2, "entry", "entries")], ["1 film", "0 films", "2 entries"]
        )
        self.assertEqual([whole_number(t) for t in (" 12 ", "-3", "0")], [12, -3, 0])
        self.assertEqual([whole_number(t) for t in ("", "²", "--5", "1.5", "9" * 5000)], [None] * 5)

    def test_half_a_character(self):
        self.assertEqual(parse_json('{"a": "x\\ud83d", "b": ["\\ud83c\\udfac"]}'), {"a": "x?", "b": ["🎬"]})


class References(unittest.TestCase):
    def test_known_sites(self):
        for text, scheme, value in (
            ("https://www.imdb.com/title/tt0041959/?ref_=nv_sr_1", "imdb", "tt0041959"),
            ("https://m.imdb.com/title/tt0041959", "imdb", "tt0041959"),
            ("https://www.imdb.com/fr/title/tt0041959/", "imdb", "tt0041959"),
            ("imdb.com/title/tt0041959", "imdb", "tt0041959"),
            ("tt0041959", "imdb", "tt0041959"),
            ("https://www.themoviedb.org/movie/1092-the-third-man", "tmdb_film", "1092"),
            ("https://www.themoviedb.org/tv/1920-twin-peaks", "tmdb_series", "1920"),
            ("https://letterboxd.com/film/the-third-man/", "letterboxd", "the-third-man"),
            ("https://letterboxd.com/someone/film/the-third-man/1/", "letterboxd", "the-third-man"),
            ("https://www.wikidata.org/wiki/Q271830", "wikidata", "Q271830"),
            ("Q271830", "wikidata", "Q271830"),
            ("https://www.tvmaze.com/shows/156/twin-peaks", "tvmaze", "156"),
        ):
            with self.subTest(text):
                self.assertEqual(parse_reference(text), ExternalId(scheme, value))

    def test_everything_else(self):
        for text in (
            "https://imdb.com.example.org/title/tt0041959/",
            "https://example.org/imdb.com/title/tt0041959/",
            "https://notimdb.com/title/tt0041959/",
            "https://www.imdb.com/name/nm0000001/",
            "https://www.imdb.com/title/tt12/",
            "javascript://imdb.com/title/tt0041959/",
            "The Third Man",
            "",
            None,
        ):
            with self.subTest(text):
                self.assertIsNone(parse_reference(text))


if __name__ == "__main__":
    unittest.main()
