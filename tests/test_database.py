import datetime as dt
import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from watchlist import backup, library
from watchlist.db import KEEP_DAILY, KEEP_SAFETY, MIGRATIONS, Database, DatabaseError

from .support import ON_WINDOWS


class DatabaseCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def open(self, migrations=None):
        return Database(self.folder / "watchlist.db", self.folder / "backups", migrations)

    def filled(self):
        database = self.open()
        database.prepare()
        with database.write() as con:
            library.add_title(con, {"title": "Low Tide", "rating": 7})
        return database

    def titles(self, database):
        with database.read() as con:
            return [row["title"] for row in con.execute("SELECT title FROM titles")]


class Upgrades(DatabaseCase):
    def test_a_new_file(self):
        database = self.open()
        database.prepare()
        self.assertEqual(database.version(), len(MIGRATIONS))
        database.prepare()

    def test_an_older_file_is_upgraded_after_a_copy(self):
        self.filled()
        newer = self.open(MIGRATIONS + [("ALTER TABLE titles ADD COLUMN mood TEXT NOT NULL DEFAULT 'calm'",)])
        newer.prepare()
        self.assertEqual(newer.version(), len(MIGRATIONS) + 1)
        with newer.read() as con:
            row = con.execute("SELECT title, rating, mood FROM titles").fetchone()
        self.assertEqual(tuple(row), ("Low Tide", 7, "calm"))
        copies = [p.name for p in (self.folder / "backups").iterdir()]
        self.assertEqual(len(copies), 1)
        self.assertIn("before-upgrade", copies[0])

    def test_a_failed_upgrade_changes_nothing(self):
        self.filled()
        broken = self.open(MIGRATIONS + [("ALTER TABLE titles ADD COLUMN mood TEXT", "THIS IS NOT SQL")])
        with self.assertRaises(sqlite3.Error):
            broken.prepare()
        database = self.open()
        self.assertEqual(database.version(), len(MIGRATIONS))
        self.assertEqual(self.titles(database), ["Low Tide"])
        with database.read() as con:
            self.assertNotIn("mood", [row["name"] for row in con.execute("PRAGMA table_info(titles)")])

    def test_a_file_from_a_newer_version_is_left_alone(self):
        self.open(MIGRATIONS + [("CREATE TABLE later (x)",)]).prepare()
        with self.assertRaises(DatabaseError) as caught:
            self.open().prepare()
        self.assertIn("newer version", str(caught.exception))

    def test_something_that_is_not_a_database(self):
        (self.folder / "watchlist.db").write_bytes(b"hello " * 1000)
        with self.assertRaises(DatabaseError):
            self.open().prepare()

    @unittest.skipIf(ON_WINDOWS, "Windows has no such permissions")
    def test_only_the_owner_can_read_it(self):
        database = self.filled()
        database.daily_backup()
        for path in [database.path, *database.backups.iterdir()]:
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path.name)
        self.assertEqual(stat.S_IMODE(os.stat(database.backups).st_mode), 0o700)


class Copies(DatabaseCase):
    def test_one_a_day_for_fourteen_days(self):
        database = self.filled()
        start = dt.date(2026, 1, 1)
        for offset in range(20):
            self.assertIsNotNone(database.daily_backup(start + dt.timedelta(days=offset)))
        self.assertIsNone(database.daily_backup(start + dt.timedelta(days=19)))
        names = sorted(p.name for p in database.backups.iterdir())
        self.assertEqual(len(names), KEEP_DAILY)
        self.assertEqual((names[0], names[-1]), ("watchlist-2026-01-07.db", "watchlist-2026-01-20.db"))
        self.assertEqual(backup.newest_backup(database), "2026-01-20")

    def test_safety_copies(self):
        database = self.filled()
        for number in range(KEEP_SAFETY + 3):
            database.safety_copy("test-{}".format(number))
        self.assertEqual(len(list(database.backups.iterdir())), KEEP_SAFETY)

    def test_put_a_copy_back(self):
        database = self.filled()
        copy = database.copy_to(self.folder / "copy.db")
        with database.write() as con:
            library.add_title(con, {"title": "Later"})
        database.replace_with(copy)
        self.assertEqual(self.titles(database), ["Low Tide"])
        self.assertTrue(any("before-restore" in p.name for p in database.backups.iterdir()))

    def test_a_copy_that_is_something_else(self):
        database = self.filled()
        wrong = self.folder / "wrong.db"
        con = sqlite3.connect(str(wrong))
        con.execute("CREATE TABLE x (y)")
        con.close()
        for content in (None, b"not a database at all " * 100):
            if content:
                wrong.write_bytes(content)
            with self.subTest(content=bool(content)), self.assertRaises(DatabaseError):
                database.replace_with(wrong)
        self.assertEqual(self.titles(database), ["Low Tide"])


class Together(DatabaseCase):
    def test_many_writers(self):
        database = self.open()
        database.prepare()
        problems = []

        def work(name):
            try:
                for number in range(10):
                    with database.write() as con:
                        library.add_title(con, {"title": "Film {} {}".format(name, number)})
            except Exception as error:  # noqa: BLE001
                problems.append(error)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((problems, len(self.titles(database))), ([], 60))

    def test_an_error_undoes_everything(self):
        database = self.open()
        database.prepare()
        with self.assertRaises(RuntimeError), database.write() as con:
            library.add_title(con, {"title": "Half done"})
            raise RuntimeError
        self.assertEqual(self.titles(database), [])
