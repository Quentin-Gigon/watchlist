import csv
import io
import json

from watchlist import backup, library
from watchlist.demo import fill
from watchlist.importers import read
from watchlist.library import Invalid

from .support import AppCase


class Letterboxd(AppCase):
    def export(self, watchlist=False):
        with self.app.db.read() as con:
            return backup.letterboxd_csv(con, watchlist)

    def test_watched_and_to_watch_apart(self):
        fill(self.app)
        watched = list(csv.DictReader(io.StringIO(self.export())))
        self.assertEqual(
            list(watched[0]), ["imdbID", "tmdbID", "Title", "Year", "Directors", "Rating10", "WatchedDate"]
        )
        third_man = next(row for row in watched if row["Title"] == "The Third Man")
        self.assertEqual(
            (third_man["imdbID"], third_man["Rating10"], third_man["Directors"]), ("tt0041959", "9", "Carol Reed")
        )
        to_watch = list(csv.DictReader(io.StringIO(self.export(True))))
        self.assertNotIn("Rating10", to_watch[0])
        names = {row["Title"] for row in watched + to_watch}
        self.assertTrue({"M", "The Apartment"} <= names)
        self.assertFalse({"Fawlty Towers", "Cleopatra"} & names, "no series and nothing dropped")

    def test_notes_are_not_in_it(self):
        fill(self.app)
        self.assertNotIn("zither", self.export())

    def test_awkward_names_survive(self):
        with self.app.db.write() as con:
            library.add_title(con, {"title": '=1+1, "quoted"', "rating": 5})
        row = read("watchlist-watched.csv", self.export().encode("utf-8")).rows[0]
        self.assertEqual((row.title, row.rating, row.status), ('=1+1, "quoted"', 5, "watched"))


class Restore(AppCase):
    def content(self):
        with self.app.db.read() as con:
            return backup.full_backup(con)

    def test_there_and_back(self):
        fill(self.app)
        before = self.content()
        data = json.dumps(before).encode("utf-8")
        with self.app.db.write() as con:
            con.execute("DELETE FROM titles")
            library.add_title(con, {"title": "Something else"})
        self.assertEqual(backup.restore(self.app.db, data), "28 titles restored.")
        self.assertEqual(self.content()["titles"], before["titles"])

    def test_into_another_folder(self):
        fill(self.app)
        before = self.content()
        self.folder = self.folder / "second"
        self.app = self.open_app()
        backup.restore(self.app.db, json.dumps(before).encode("utf-8"))
        self.assertEqual(self.content()["titles"], before["titles"])

    def test_damage_is_noticed_before_anything_changes(self):
        fill(self.app)
        good = self.content()

        def damaged(change):
            copy = json.loads(json.dumps(good))
            change(copy)
            return json.dumps(copy).encode("utf-8")

        cases = {
            "not json": b"hello",
            "deep nesting": b"[" * 100000,
            "another file": b'{"titles": []}',
            "newer": damaged(lambda c: c.update(format_version=99)),
            "no name": damaged(lambda c: c["titles"][3].update(title=" ")),
            "status": damaged(lambda c: c["titles"][3].update(status="x")),
            "rating": damaged(lambda c: c["titles"][3].update(rating=11)),
            "rating as text": damaged(lambda c: c["titles"][3].update(rating="9")),
            "link": damaged(lambda c: c["titles"][3].update(link="javascript:alert(1)")),
            "poster": damaged(lambda c: c["titles"][3].update(poster="file:///etc/passwd")),
            "date": damaged(lambda c: c["titles"][3].update(watched_on="yesterday")),
            "label": damaged(lambda c: c["titles"][3]["labels"][0].update(type="x")),
            "episode": damaged(lambda c: c["titles"][13]["episodes"][0].update(season="x")),
            "twice": damaged(lambda c: c["titles"].append(c["titles"][0])),
            "same identifier": damaged(lambda c: c["titles"][1].update(external_ids=c["titles"][0]["external_ids"])),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(Invalid):
                backup.restore(self.app.db, data)
        self.assertEqual(self.content()["titles"], good["titles"])

    def test_unknown_fields_are_ignored(self):
        fill(self.app)
        content = self.content()
        content["titles"][0]["extra; DROP TABLE titles"] = "x"
        self.assertIn("restored", backup.restore(self.app.db, json.dumps(content).encode("utf-8")))
