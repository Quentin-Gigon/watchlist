import io
import unittest
import zipfile
from unittest import mock

from watchlist import importers
from watchlist.importers import ImportProblem, read


def pack(**files):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name.replace("__", "/").replace("_csv", ".csv"), text)
    return target.getvalue()


HEAD = "Date,Name,Year,Letterboxd URI"
WATCHED = (
    HEAD + "\n2024-01-02,The Paper Harbour,2004,https://boxd.it/aaa\n2024-01-03,Low Tide,2011,https://boxd.it/bbb\n"
)
RATINGS = HEAD + ",Rating\n2024-01-02,The Paper Harbour,2004,https://boxd.it/aaa,4.5\n"
DIARY = (
    HEAD + ",Rating,Rewatch,Tags,Watched Date\n"
    "2024-02-01,The Paper Harbour,2004,https://boxd.it/x1,4.5,,,2024-01-31\n"
    "2023-02-01,The Paper Harbour,2004,https://boxd.it/x2,4,,,2023-01-31\n"
    "2024-03-01,Low Tide,2011,https://boxd.it/x3,3.5,,,2024-02-28\n"
)
WATCHLIST = HEAD + "\n2024-05-01,Salt,2019,https://boxd.it/ccc\n2024-05-01,Low Tide,2011,https://boxd.it/bbb\n"


class Letterboxd(unittest.TestCase):
    def test_a_whole_export(self):
        parsed = read(
            "letterboxd-someone.zip",
            pack(
                watched_csv=WATCHED,
                ratings_csv=RATINGS,
                diary_csv=DIARY,
                watchlist_csv=WATCHLIST,
                profile_csv="Name\nx\n",
            ),
        )
        self.assertEqual(parsed.format, "Letterboxd")
        rows = {row.title: row for row in parsed.rows}
        self.assertEqual(set(rows), {"The Paper Harbour", "Low Tide", "Salt"})
        harbour, tide, salt = rows["The Paper Harbour"], rows["Low Tide"], rows["Salt"]
        self.assertEqual(
            (harbour.status, harbour.rating, harbour.watched_on, harbour.added_on),
            ("watched", 9, "2024-01-31", "2024-01-02"),
        )
        self.assertEqual((tide.status, tide.rating, tide.watched_on), ("watched", 7, "2024-02-28"))
        self.assertEqual((salt.status, salt.rating, salt.kind), ("want_to_watch", None, "film"))
        self.assertIn("1 film on the Letterboxd watchlist is also watched", parsed.notes[0])

    def test_inside_a_folder_and_without_deleted_entries(self):
        parsed = read(
            "x.zip",
            pack(**{"export__watched_csv": WATCHED, "export__deleted__diary_csv": DIARY, "likes__films_csv": WATCHED}),
        )
        self.assertEqual([row.watched_on for row in parsed.rows], [None, None])

    def test_two_films_with_one_name_and_year(self):
        text = HEAD + "\n2024-01-02,Twins,2008,https://boxd.it/aaa\n2024-01-03,Twins,2008,https://boxd.it/bbb\n"
        self.assertEqual(len(read("watched.csv", text.encode()).rows), 2)

    def test_single_files(self):
        self.assertEqual(read("watchlist.csv", WATCHLIST.encode()).rows[0].status, "want_to_watch")
        self.assertEqual(read("watched.csv", WATCHED.encode()).rows[0].status, "watched")
        self.assertEqual(read("ratings.csv", RATINGS.encode()).rows[0].rating, 9)
        self.assertEqual(read("diary.csv", DIARY.encode()).rows[0].watched_on, "2024-01-31")

    def test_a_folder_compressed_on_a_mac(self):
        """Safari unpacks the export by itself. Compressing the folder again adds a few files."""
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w") as archive:
            for name, text in (
                ("letterboxd-someone/.DS_Store", "x"),
                ("letterboxd-someone/likes/watched.csv", RATINGS),
                ("letterboxd-someone/watched.csv", WATCHED),
                ("__MACOSX/letterboxd-someone/._watched.csv", "x"),
                ("__MACOSX/watched.csv", "x"),
            ):
                archive.writestr(name, text)
        self.assertEqual(
            [row.title for row in read("Archive.zip", target.getvalue()).rows], ["The Paper Harbour", "Low Tide"]
        )

    def test_stars(self):
        self.assertEqual(
            [importers._stars(t) for t in ("0.5", "5", "3.5", "", "0", "5.5", "3.3", "x", "nan", "inf")],
            [1, 10, 7] + [None] * 7,
        )


class IMDb(unittest.TestCase):
    def test_ratings_and_watchlist(self):
        ratings = (
            "Const,Your Rating,Date Rated,Title,Original Title,URL,Title Type,IMDb Rating,Runtime (mins),Year,Genres,Num Votes,Release Date,Directors\n"
            "tt9000101,8,2024-01-05,The Paper Harbour,Der Papierhafen,u,Movie,7.1,112,2004,Drama,10,2004-05-01,Ada Linden\n"
            "tt9000201,9,2024-01-06,Station Road,Station Road,u,TV Series,7.9,45,2015,Drama,10,2015-01-01,\n"
            "tt9000999,9,2024-01-06,Part 1,Part 1,u,TV Episode,7.9,45,2015,Drama,10,2015-01-01,\n"
        )
        parsed = read("ratings.csv", ratings.encode())
        self.assertEqual(parsed.format, "IMDb")
        self.assertEqual(
            [(r.ids["imdb"], r.kind, r.rating, r.status) for r in parsed.rows],
            [("tt9000101", "film", 8, "watched"), ("tt9000201", "series", 9, "watched")],
        )
        self.assertEqual((parsed.rows[0].directors, parsed.rows[0].watched_on), (["Ada Linden"], None))
        self.assertIn("1 row left out", parsed.notes[0])
        watchlist = "Position,Const,Created,Modified,Description,Title,Title Type,Year\n1,tt9000104,2024-02-03,2024-02-03,,Salt,Movie,2019\n"
        row = read("watchlist.csv", watchlist.encode()).rows[0]
        self.assertEqual((row.status, row.added_on), ("want_to_watch", "2024-02-03"))


class AnyCsv(unittest.TestCase):
    def rows(self, text, encoding="utf-8"):
        return read("list.csv", text.encode(encoding)).rows

    def test_the_documented_columns(self):
        row = self.rows(
            "imdbID,Title,Year,Directors,Type,Status,Rating\ntt9000101,The Paper Harbour,2004,Ada Linden,film,watched,9\n"
        )[0]
        self.assertEqual((row.ids, row.title, row.year, row.directors, row.kind, row.status, row.rating),
                         ({"imdb": "tt9000101"}, "The Paper Harbour", 2004, ["Ada Linden"], "film", "watched", 9))  # fmt: skip

    def test_other_spellings(self):
        text = (
            "Name;Release Year;Kind;State;Link\nCafé;2001;TV show;Plan to watch;https://www.imdb.com/title/tt9000201/\n"
        )
        for encoding in ("utf-8", "utf-8-sig", "cp1252", "utf-16"):
            with self.subTest(encoding):
                row = self.rows(text, encoding)[0]
                self.assertEqual(
                    (row.title, row.year, row.kind, row.status, row.ids),
                    ("Café", 2001, "series", "want_to_watch", {"imdb": "tt9000201"}),
                )

    def test_quotes_and_line_breaks(self):
        row = self.rows('Title,Note\n"One, ""Two""","first\nsecond"\n')[0]
        self.assertEqual((row.title, row.note), ('One, "Two"', "first\nsecond"))

    def test_half_steps_out_of_five_are_doubled(self):
        parsed = read("list.csv", b"Title,Rating\nA,4.5\nB,3\n")
        self.assertEqual([row.rating for row in parsed.rows], [9, 6])
        self.assertIn("doubled", parsed.notes[0])
        self.assertEqual([row.rating for row in self.rows("Title,Rating\nA,8\nB,3\n")], [8, 3])

    def test_what_cannot_be_read_is_said(self):
        parsed = read("list.csv", b"Title,Status,Rating\nA,someday,great\n")
        self.assertEqual((parsed.rows[0].rating, parsed.rows[0].status), (None, "want_to_watch"))
        self.assertEqual(len(parsed.notes), 2)

    def test_a_documentary_can_be_a_film_or_a_series(self):
        row = self.rows("Title,Type\nHow Glass Is Made,Documentary\n")[0]
        self.assertEqual((row.kind, row.documentary), (None, True))

    def test_a_bad_link_is_dropped(self):
        self.assertEqual(self.rows("Title,Link\nA,javascript:alert(1)\n")[0].link, "")


class BadFiles(unittest.TestCase):
    def refuse(self, data, words, name="file.csv"):
        with self.assertRaises(ImportProblem) as caught:
            read(name, data)
        self.assertIn(words, str(caught.exception))

    def test_not_usable(self):
        self.refuse(b"", "empty")
        self.refuse(b"  \n ", "empty")
        self.refuse(b"PK\x03\x04broken", "damaged", "x.zip")
        self.refuse(b"%PDF-1.7", "not a CSV")
        self.refuse(b'{"format": "watchlist-backup"}', "Restore")
        self.refuse(b"a,b\n1,2\n", "columns")
        self.refuse(b"Title,Year\n", "No titles")
        self.refuse(pack(notes_csv="a,b\n1,2\n", more_csv="a,b\n1,2\n"), "not a Letterboxd export")

    def test_a_damaged_zip_is_read_or_refused(self):
        good = pack(watched_csv=WATCHED)
        refused = 0
        for position in range(len(good)):
            for value in (0, 255, good[position] ^ 1):
                try:
                    read("x.zip", good[:position] + bytes([value]) + good[position + 1 :])
                except ImportProblem:
                    refused += 1
        self.assertGreater(refused, 100)

    def test_a_zip_bomb(self):
        data = pack(watched_csv=HEAD + "\n" + "x" * (importers.MAX_UNPACKED + 10))
        self.assertLess(len(data), 200_000)
        self.refuse(data, "unpacks to more")

    def test_the_limit_counts_for_all_files_together(self):
        with mock.patch.object(importers, "MAX_UNPACKED", 1000):
            self.refuse(pack(watched_csv=WATCHED + "x" * 700, ratings_csv=RATINGS + "x" * 700), "unpacks to more")

    def test_too_many_files_rows_and_columns(self):
        with mock.patch.object(importers, "MAX_FILES", 1):
            self.refuse(pack(watched_csv=WATCHED, ratings_csv=RATINGS), "too many files")
        with mock.patch.object(importers, "MAX_ROWS", 2):
            self.refuse(b"Title\nA\nB\nC\n", "more than 2 titles")
        self.refuse(("Title," + ",".join(map(str, range(1000))) + "\nA\n").encode(), "columns")
        with mock.patch.object(importers, "MAX_UPLOAD", 10):
            self.refuse(b"Title\nLonger than ten\n", "larger")

    def test_names_that_climb_out_of_the_zip_are_only_names(self):
        parsed = read("x.zip", pack(**{"..__..__watched_csv": "x"}, watched_csv=WATCHED))
        self.assertEqual(len(parsed.rows), 2)
