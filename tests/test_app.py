import datetime as dt
from unittest import mock

from watchlist import imports, library
from watchlist.importers import read
from watchlist.library import Duplicate, Invalid, NotFound
from watchlist.sources import SourceError
from watchlist.sources.open_data import OpenData

from .pretend import Pretend, reply
from .support import AppCase


class LiveCase(AppCase):
    """The real source code, talking to the pretend services."""

    def make_source(self):
        self.pretend = Pretend.for_test(self)
        source = OpenData("Watchlist/test", pretend_server=self.pretend.address)
        source.client.sleep = lambda seconds: None
        self.addCleanup(source.cache.close)
        return source

    def add(self, **fields):
        return self.app.add(fields)[0]

    def get(self, title_id):
        with self.app.db.read() as con:
            return library.get_details(con, title_id)

    def everything(self):
        with self.app.db.read() as con:
            return {t["title"]: t for t in library.find_titles(con, {"limit": 500, "sort": "title"})["titles"]}


class Adding(LiveCase):
    def test_from_search(self):
        entry = self.add(ids={"wikidata": "Q101"}, type="film")
        self.assertEqual(
            (entry["title"], entry["year"], entry["runtime"], entry["directors"]),
            ("The Paper Harbour", 2004, 112, ["Ada Linden"]),
        )
        self.assertEqual(entry["ids"]["imdb"], "tt9000101")

    def test_from_a_link(self):
        entry = self.add(link="https://www.imdb.com/title/tt9000201/", status="watching")
        self.assertEqual(
            (entry["type"], entry["title"], entry["status"], entry["link"]), ("series", "Station Road", "watching", "")
        )
        self.assertEqual(entry["progress"]["total"], 5)

    def test_twice(self):
        self.add(ids={"wikidata": "Q101"})
        for fields in (
            {"ids": {"wikidata": "Q101"}},
            {"link": "https://www.imdb.com/title/tt9000101/"},
            {"link": "https://letterboxd.com/film/the-paper-harbour/"},
        ):
            with self.subTest(fields), self.assertRaises(Duplicate):
                self.app.add(fields)

    def test_by_hand(self):
        entry = self.add(title="A Film Nobody Listed", link="https://example.org/film", type="film")
        self.assertEqual((entry["link"], entry["ids"]), ("https://example.org/film", {}))
        self.assertEqual(self.pretend.asked, [])

    def test_a_link_nobody_knows(self):
        with self.assertRaises(NotFound):
            self.app.add({"link": "https://www.imdb.com/title/tt9999999/"})
        entry = self.add(link="https://www.imdb.com/title/tt9999999/", title="Unknown")
        self.assertEqual(entry["link"], "https://www.imdb.com/title/tt9999999/")

    def test_bad_identifiers(self):
        for ids in ({"wikidata": "Q101|Q102"}, {"evil": "1"}, ["Q101"], {"tvmaze": "../1"}):
            with self.subTest(ids), self.assertRaises(Invalid):
                self.app.add({"ids": ids})

    def test_without_a_connection_the_details_follow_later(self):
        self.pretend.plan = [lambda request: reply(request, 500)] * 2
        entry, notes = self.app.add({"ids": {"wikidata": "Q101"}, "title": "The Paper Harbour", "year": 2004})
        self.assertEqual((entry["title"], entry["runtime"]), ("The Paper Harbour", None))
        self.assertIn("The details will follow.", notes[0])
        with self.app.db.read() as con:
            self.assertEqual(self.app.pending_details(con), 1)
        self.app.worker.step()
        self.assertEqual(self.get(entry["id"])["runtime"], 112)
        with self.app.db.read() as con:
            self.assertEqual(self.app.pending_details(con), 0)

    def test_connect_a_title_added_by_hand(self):
        entry = self.add(title="Paper Harbour (that ferry film)", note="From Mia")
        after = self.app.identify(entry["id"], link="https://www.imdb.com/title/tt9000101/")
        self.assertEqual(
            (after["id"], after["runtime"], after["note"], after["title"]),
            (entry["id"], 112, "From Mia", "Paper Harbour (that ferry film)"),
        )
        other = self.add(title="Something else")
        with self.assertRaises(Duplicate):
            self.app.identify(other["id"], link="https://www.imdb.com/title/tt9000101/")

    def test_search_marks_what_is_there(self):
        self.add(ids={"wikidata": "Q102"}, rating=7)
        results = self.app.search("low tide")["results"]
        self.assertEqual([(r["year"], bool(r["in_list"])) for r in results], [(2011, True), (1974, False)])
        self.assertEqual(results[0]["in_list"]["rating"], 7)
        with self.assertRaises(Invalid):
            self.app.search("  ")
        self.assertIn("not a link", self.app.search("https://example.org/x")["problems"][0])


class SomethingNew(LiveCase):
    def test_reasons_are_true_and_nothing_is_repeated(self):
        self.assertIn("Rate a few films", self.app.discover()["notes"][0])
        self.add(ids={"wikidata": "Q101"}, rating=9)
        self.add(ids={"wikidata": "Q102"})
        found = self.app.discover()["suggestions"]
        self.assertEqual([s["title"] for s in found], ["Salt"])
        self.assertEqual(found[0]["reason"], "By Ada Linden. You gave The Paper Harbour 9.")
        self.assertEqual(self.app.discover(exclude=["Q104"])["suggestions"], [])

    def test_low_ratings_lead_nowhere(self):
        self.add(ids={"wikidata": "Q101"}, rating=5)
        self.assertEqual(self.app.discover()["suggestions"], [])


CSV = """imdbID,Title,Year,Directors,Type,Status,Rating
tt9000101,The Paper Harbour,2004,Ada Linden,film,watched,9
,Low Tide,2011,,film,want to watch,
,Low Tide,1990,,film,want to watch,
,Twins,2008,,film,want to watch,
,Twins,2008,Chiara Moss,film,want to watch,
tt9000105,A Completely Different Name,1950,,film,want to watch,
tt9000201,Station Road,2015,,series,watched,
,Nobody Knows This One,2020,,film,want to watch,
tt9999999,,,,film,want to watch,
"""


class Importing(LiveCase):
    def start(self, text=CSV):
        with self.app.db.write() as con:
            return imports.start(con, read("list.csv", text.encode("utf-8")))

    def match(self):
        for _ in range(20):
            if not imports.match_some(self.app.db, self.app.source):
                return

    def view(self, number):
        with self.app.db.read() as con:
            return imports.view(con, number)

    def save(self, number):
        with self.app.db.write() as con:
            return imports.commit(con, number)

    def test_nothing_is_guessed(self):
        number = self.start()
        self.match()
        rows = self.view(number)["rows"]
        self.assertEqual(
            [(row["outcome"], row["choice"]) for row in rows],
            [
                ("matched", 0),
                ("matched", 0),
                ("unsure", "skip"),
                ("unsure", "skip"),
                ("matched", 0),
                ("unsure", "skip"),
                ("matched", 0),
                ("missing", "skip"),
                ("missing", "skip"),
            ],
        )
        self.assertEqual(rows[2]["reason"], "Same name, but another year.")
        self.assertEqual(rows[3]["reason"], "More than one title has this name and year.")
        self.assertEqual(rows[4]["candidates"][0]["ids"]["wikidata"], "Q108")
        self.assertIn("another name", rows[5]["reason"])
        self.assertEqual(self.everything(), {}, "nothing is saved yet")

    def test_saving_and_what_is_left_out(self):
        number = self.start()
        with self.assertRaises(Invalid):
            self.save(number)
        self.match()
        by = [c["directors"] for c in self.view(number)["rows"][3]["candidates"]]
        with self.app.db.write() as con:
            imports.choose(con, number, 3, by.index(["Bruno Keller"]))
            imports.choose(con, number, 7, "manual")
            for position, choice in ((3, 9), (3, True), (3, "x"), (0, "add"), (8, "manual")):
                with self.assertRaises(Invalid):
                    imports.choose(con, number, position, choice)
            with self.assertRaises(NotFound):
                imports.choose(con, number, 99, "skip")
        result = self.save(number)
        self.assertEqual(
            (result["added"], result["by_hand"], result["updated"] + result["unchanged"], len(result["left_out"])),
            (5, 1, 0, 3),
        )
        titles = self.everything()
        self.assertEqual((titles["The Paper Harbour"]["rating"], titles["The Paper Harbour"]["status"]), (9, "watched"))
        self.assertEqual(
            titles["Station Road"]["progress"]["seen"] if titles["Station Road"]["progress"] else 0,
            0,
            "no invented episodes",
        )
        self.app.worker.step()
        self.assertEqual(self.everything()["The Paper Harbour"]["runtime"], 112)
        with self.assertRaises(Invalid):
            self.save(number)

    def test_again_changes_nothing_the_owner_did(self):
        self.match_and_save()
        harbour = self.everything()["The Paper Harbour"]
        with self.app.db.write() as con:
            library.update_title(con, harbour["id"], {"rating": 4, "note": "Mine"})
        before = self.everything()
        result = self.match_and_save()
        # Five: the row about “Twins” without a director now has a title with that name and year.
        self.assertEqual((result["added"], result["by_hand"], result["updated"], result["unchanged"]), (0, 0, 0, 5))
        self.assertEqual(self.everything(), before)

    def test_names_stay_as_in_the_file(self):
        text = "imdbID,Title,Year\ntt9000101,Der Papierhafen,2004\ntt9000105,Nine Dors Down,1999\n"
        number = self.start(text)
        self.match()
        rows = self.view(number)["rows"]
        self.assertEqual([row["candidates"][0].get("called") for row in rows], ["Der Papierhafen", None])
        self.assertEqual(rows[1]["reason"], "Same IMDb number. The file says “Nine Dors Down”.")
        self.save(number)
        self.app.worker.step()
        titles = self.everything()
        # Another real name is kept, a mistake is not.
        self.assertEqual(sorted(titles), ["Der Papierhafen", "Nine Doors Down"])
        self.assertEqual((titles["Der Papierhafen"]["runtime"], titles["Der Papierhafen"]["original_title"]), (112, ""))
        self.assertEqual(self.match_and_save(text)["unchanged"], 2)

    def test_a_film_under_its_letterboxd_name(self):
        self.assertEqual(self.match_and_save("Title,Year\nGlacier: Beneath the Ice,2020\n")["added"], 1)
        self.app.worker.step()
        self.assertEqual(self.everything()["Glacier: Beneath the Ice"]["ids"]["wikidata"], "Q111")

    def test_a_series_under_its_other_name(self):
        text = "Title,Year,Type\nDas lange Feld,2020,series\n"
        self.assertEqual(self.match_and_save(text)["added"], 1)
        self.app.worker.step()
        self.assertEqual(self.everything()["Das lange Feld"]["ids"]["tvmaze"], "302")
        self.assertEqual(self.match_and_save(text)["unchanged"], 1)

    def test_the_file_fills_what_the_film_database_lacks(self):
        self.match_and_save("imdbID,Title,Year,Directors\ntt9000109,Hardly Known,1980,Bruno Keller\n")
        self.app.worker.step()
        entry = self.everything()["Hardly Known"]
        self.assertEqual(
            (entry["year"], entry["directors"], entry["ids"]["wikidata"]), (1980, ["Bruno Keller"], "Q109")
        )

    def test_titles_without_a_year_are_known_the_next_time(self):
        text = "Title,Directors,Type\nHome Movie,,film\nCorner Shop,Ana Lindt,film\n"
        number = self.start(text)
        self.match()
        with self.app.db.write() as con:
            for position in (0, 1):
                imports.choose(con, number, position, "manual")
        self.assertEqual(self.save(number)["by_hand"], 2)
        self.assertEqual(self.match_and_save(text)["unchanged"], 2)
        # The owner adds the year. The director still says which film it is.
        with self.app.db.write() as con:
            library.update_title(con, self.everything()["Corner Shop"]["id"], {"year": 1998})
        self.assertEqual(self.match_and_save(text)["unchanged"], 2)

    def test_two_films_with_one_name_by_one_director(self):
        for year in (1997, 2007):
            self.add(title="Corner Shop", type="film", year=year, directors=["Ana Lindt"])
        result = self.match_and_save("Title,Directors,Rating\nCorner Shop,Ana Lindt,8\n")
        self.assertEqual((result["updated"], result["unchanged"], len(result["left_out"])), (0, 0, 1))
        self.assertEqual(self.rows("SELECT rating FROM titles"), [(None,), (None,)])

    def test_another_film_with_the_same_name_and_year(self):
        self.match_and_save("Title,Year,Directors,Rating\nTwins,2008,Chiara Moss,9\n")
        result = self.match_and_save("Title,Year,Directors,Rating\nTwins,2008,Bruno Keller,3\n")
        self.assertEqual(result["added"], 1)
        self.assertEqual(sorted(self.rows("SELECT rating FROM titles")), [(3,), (9,)])

    def match_and_save(self, text=CSV):
        number = self.start(text)
        self.match()
        return self.save(number)

    def test_a_later_export_fills_the_gaps(self):
        self.match_and_save()
        result = self.match_and_save(
            "imdbID,Title,Year,Type,Status,Rating,Watched Date\ntt9000102,Low Tide,2011,film,watched,8,2024-01-01\n"
        )
        self.assertEqual(result["updated"], 1)
        tide = self.everything()["Low Tide"]
        self.assertEqual((tide["status"], tide["rating"], tide["watched_on"]), ("watched", 8, "2024-01-01"))

    def test_it_never_goes_backwards(self):
        self.match_and_save()
        self.match_and_save("imdbID,Title,Year,Status\ntt9000101,The Paper Harbour,2004,want to watch\n")
        self.assertEqual(self.everything()["The Paper Harbour"]["status"], "watched")

    def test_the_same_title_twice_in_one_file(self):
        result = self.match_and_save("Title,Year,Status,Rating\nSalt,2019,want to watch,\nSalt,2019,watched,6\n")
        self.assertEqual((result["added"], result["updated"]), (1, 1))
        self.assertEqual(self.everything()["Salt"]["rating"], 6)

    def test_an_interruption_loses_nothing(self):
        number = self.start("Title,Year\n" + "".join("Film {},2001\n".format(n) for n in range(25)) + "Salt,2019\n")
        imports.match_some(self.app.db, self.app.source)
        self.assertEqual(self.view(number)["outcomes"]["waiting"], 6)
        with (
            mock.patch.object(self.app.source, "propose", side_effect=SourceError("down")),
            self.assertRaises(SourceError),
        ):
            imports.match_some(self.app.db, self.app.source)
        self.assertEqual(self.view(number)["state"], "matching")
        again = self.open_app()
        imports.match_some(again.db, self.app.source)
        self.assertEqual((self.view(number)["state"], self.view(number)["outcomes"]["matched"]), ("ready", 1))

    def test_a_new_file_replaces_the_open_one(self):
        first = self.start()
        second = self.start()
        with self.assertRaises(NotFound):
            self.view(first)
        with self.app.db.write() as con:
            self.assertEqual(imports.current(con)["id"], second)
            imports.discard(con, second)
            self.assertIsNone(imports.current(con))


class Background(LiveCase):
    def test_once_a_day(self):
        self.app.worker.daily()
        self.app.worker.daily()
        self.assertEqual(len(list(self.app.db.backups.iterdir())), 1)

    def test_removed_titles_are_forgotten_after_a_month(self):
        entry = self.add(title="Gone")
        with self.app.db.write() as con:
            library.remove_title(con, entry["id"])
            con.execute("UPDATE removed SET removed_at = '2020-01-01T00:00:00Z'")
        self.app.worker.daily()
        self.assertEqual(self.rows("SELECT count(*) FROM removed"), [(0,)])

    def test_running_series_are_looked_at_every_week(self):
        entry = self.add(ids={"tvmaze": "301"}, type="series")
        film = self.add(ids={"wikidata": "Q101"})
        self.assertFalse(self.app.worker.refresh_old())
        week_ago = (dt.date.today() - dt.timedelta(days=8)).isoformat() + "T00:00:00Z"
        with self.app.db.write() as con:
            con.execute("UPDATE titles SET refreshed_at = ?", (week_ago,))
        self.assertFalse(self.app.worker.refresh_old(), "an ended series and a complete film can wait")
        with self.app.db.write() as con:
            con.execute("UPDATE titles SET ended = 0 WHERE id = ?", (entry["id"],))
        self.assertTrue(self.app.worker.refresh_old())
        fresh = dict(self.rows("SELECT id, refreshed_at FROM titles"))
        self.assertGreater(fresh[entry["id"]], week_ago)
        self.assertEqual(fresh[film["id"]], week_ago)

    def test_a_title_the_source_lost_is_not_asked_for_again_and_again(self):
        with self.app.db.write() as con:
            library.add_title(con, {"title": "Lost"}, {"wikidata": "Q999"})
        self.assertTrue(self.app.worker.complete_details())
        self.assertFalse(self.app.worker.complete_details())

    def test_a_problem_is_shown_and_does_not_stop_the_backups(self):
        with self.app.db.write() as con:
            library.add_title(con, {"title": "Salt"}, {"wikidata": "Q104"})
        with mock.patch.object(self.app.source, "details_many", side_effect=SourceError("Wikidata cannot be reached.")):
            self.app.worker.start()
            for _ in range(100):
                if self.app.worker.problem:
                    break
                self.app.stop.wait(0.02)
        self.app.close()
        self.app.worker.join(5)
        self.assertEqual(self.app.worker.problem, "Wikidata cannot be reached.")
        self.assertEqual(len(list(self.app.db.backups.iterdir())), 1)
