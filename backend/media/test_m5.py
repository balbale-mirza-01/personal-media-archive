"""M5: the match queue. IMDb is faked; no drive or token is involved."""
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import match_queue
from .imdb import imdb_find
from .models import HardDrive, MediaFile, MediaFolder, MediaItem
from .testing_imdb import FakeImdbMixin


def film(title, year, kind="movie"):
    return {"title": title, "year": year, "type": kind}


class RuleTests(SimpleTestCase):
    def test_what_may_be_accepted(self):
        def check(title, year, kind, found, found_year, found_kind):
            return match_queue.qualifies(
                {"title": found, "year": found_year, "media_type": found_kind},
                title, year, kind)

        self.assertTrue(check("Frozen", 2013, "movie", "Frozen", 2014, "movie"))
        self.assertTrue(check("Americas Got Talent", None, "series",
                              "America's Got Talent", 2006, "series"))
        self.assertTrue(check("Spider-Man: Brand New Day", 2026, "movie",
                              "Spider-Man Brand New Day", 2026, "movie"))
        self.assertFalse(check("Frozen", None, "movie", "Frozen", 2013, "movie"))
        self.assertFalse(check("Frozen", 2013, "movie", "Frozen", 2016, "movie"))
        self.assertFalse(check("Frozen", 2013, "movie", "Frozen", None, "movie"))
        self.assertFalse(check("Frozen", 2013, "movie", "Frozen II", 2013, "movie"))
        self.assertFalse(check("Frozen", 2013, "movie", "Frozen", 2013, "series"))
        self.assertFalse(check("Show", 2010, "series", "Show", 2019, "series"))


class QueueTests(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")
        self.titles.update({
            "tt2294629": film("Frozen", 2013),
            "tt1323045": film("Frozen", 2010),
            "tt0000010": film("Twin", 2000),
            "tt0000011": film("Twin", 2001),
            "tt0000012": film("With Love", 2021, "tvSeries"),
        })

    def folder(self, path, *files):
        kind = "series" if path.startswith("Series/") else "movie"
        title, year, imdb_id = match_queue.parse_name(path.rsplit("/", 1)[-1])
        row = MediaFolder.objects.create(
            drive=self.drive, relative_path=path, kind=kind,
            parsed_title=title, parsed_year=year, imdb_id=imdb_id)
        for name in files:
            MediaFile.objects.create(
                hard_drive=self.drive, folder=row, file_name=name,
                relative_path=f"{path}/{name}", file_path=f"{path}/{name}")
        return row

    def run_queue(self, **data):
        response = self.client.post("/api/match-queue/step/", data, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def run_one(self, path, *files):
        row = self.folder(path, *files)
        self.run_queue()
        row.refresh_from_db()
        return row

    def act(self, row, action, expected=200, **data):
        response = self.client.post(
            f"/api/match-queue/{row.id}/{action}/", data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        row.refresh_from_db()
        return response.data

    def test_id_in_name_needs_no_search(self):
        with mock.patch.object(imdb_find, "suggest") as suggest:
            row = self.run_one("Movies/Whatever (1990) tt0133093", "x.mkv")
        suggest.assert_not_called()
        self.assertEqual((row.state, row.imdb_id), ("matched", "tt0133093"))
        self.assertEqual(self.requests, [])  # no title page, so no token

    def test_stored_title_is_linked_at_once(self):
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix")
        row = self.run_one("Movies/The Matrix (1999)", "matrix.mkv")
        self.assertEqual((row.state, row.media_item), ("linked", item))
        self.assertEqual(MediaFile.objects.get().media_item, item)

    def test_title_stored_later_is_linked_on_the_next_run(self):
        row = self.run_one("Movies/The Matrix (1999)", "matrix.mkv")
        self.assertEqual(row.state, "matched")
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix")
        listed = self.client.get("/api/match-queue/").data["folders"]
        self.assertTrue(listed[0]["pending"])
        with mock.patch.object(imdb_find, "suggest") as suggest:
            self.run_queue()
        suggest.assert_not_called()
        row.refresh_from_db()
        self.assertEqual((row.state, row.media_item), ("linked", item))

    def test_year_picks_between_same_names(self):
        row = self.run_one("Movies/Frozen (2013)", "a.mkv")
        self.assertEqual((row.state, row.imdb_id), ("matched", "tt2294629"))

    def test_two_that_fit_go_to_review(self):
        row = self.run_one("Movies/Twin (2000)", "a.mkv")
        self.assertEqual((row.state, row.imdb_id), ("review", ""))
        self.assertEqual({c["imdb_id"] for c in row.candidates},
                         {"tt0000010", "tt0000011"})

    def test_film_without_year_goes_to_review(self):
        row = self.run_one("Movies/The Matrix", "movie.mkv")
        self.assertEqual(row.state, "review")

    def test_file_name_is_the_second_try(self):
        row = self.run_one("Movies/New folder", "The.Matrix.1999.720p.mkv")
        self.assertEqual((row.state, row.imdb_id), ("matched", "tt0133093"))

    def test_file_cannot_overrule_the_folder_year(self):
        row = self.run_one("Movies/Frozen (2000)", "Frozen.2013.mkv")
        self.assertEqual(row.state, "review")

    def test_folder_with_several_films_is_not_named_by_one(self):
        row = self.run_one("Movies/Collection", "The.Matrix.1999.mkv", "Frozen.2013.mkv")
        self.assertEqual(row.state, "not_found")

    def test_series_needs_no_year(self):
        row = self.run_one("Series/With Love", "With.Love.S02E04.720p.mkv")
        self.assertEqual((row.state, row.imdb_id), ("matched", "tt0000012"))

    def test_kind_filters_the_results(self):
        row = self.run_one("Movies/Breaking Bad (2008)", "a.mkv")
        self.assertEqual((row.state, row.candidates), ("not_found", []))

    def test_two_folders_of_one_title_both_link(self):
        item = MediaItem.objects.create(
            imdb_id="tt0903747", title_en="Breaking Bad", media_type="series")
        self.folder("Series/Breaking Bad (2008-2013)", "Breaking.Bad.S01E01.mkv")
        self.folder("Series/Breaking.Bad.S02.720p", "Breaking.Bad.S02E01.mkv")
        self.run_queue()
        self.assertEqual(item.folders.count(), 2)
        self.assertEqual(item.files.count(), 2)

    def test_chunks_save_progress_and_resume(self):
        for n in range(match_queue.CHUNK + 2):
            self.folder(f"Movies/Film {n} tt{n:07d}", "a.mkv")
        first = self.run_queue()
        self.assertEqual((len(first["done"]), first["remaining"]), (match_queue.CHUNK, 2))
        self.assertEqual(MediaFolder.objects.filter(state="matched").count(),
                         match_queue.CHUNK)
        # The browser was closed: a new run starts from 0 and takes the rest.
        second = self.run_queue()
        self.assertEqual((len(second["done"]), second["remaining"]), (2, 0))
        self.assertEqual(self.run_queue()["done"], [])

    def test_one_drive_only(self):
        other = HardDrive.objects.create(label="HDD2")
        self.folder("Movies/A tt0000001")
        row = MediaFolder.objects.create(
            drive=other, relative_path="Movies/B tt0000002", kind="movie")
        self.assertEqual(self.run_queue(drive=str(other.id))["done"], [row.id])

    def test_failed_search_keeps_the_folder_waiting(self):
        rows = [self.folder(f"Movies/Film {n} (2000)") for n in range(match_queue.CHUNK)]
        with mock.patch.object(imdb_find, "suggest",
                               side_effect=requests.ConnectionError("offline")):
            result = self.run_queue()
        self.assertTrue(result["halted"])
        self.assertEqual(len(result["done"]), match_queue.MAX_FAILURES)
        rows[0].refresh_from_db()
        self.assertEqual(rows[0].state, "new")
        self.assertIn("offline", rows[0].last_error)
        self.run_queue()  # back online
        rows[0].refresh_from_db()
        self.assertEqual((rows[0].state, rows[0].last_error), ("not_found", ""))

    def test_unexpected_error_does_not_block_the_queue(self):
        bad = self.folder("Movies/Bad (2000)")
        good = self.folder("Movies/Good tt0000001")
        with mock.patch.object(match_queue, "find", side_effect=KeyError("y")), \
                self.assertLogs("media.match_queue", "ERROR"):
            self.run_queue()
        bad.refresh_from_db()
        good.refresh_from_db()
        self.assertEqual((bad.state, good.state), ("new", "matched"))
        self.assertIn("Matching failed", bad.last_error)

    def test_choice_made_during_a_search_wins(self):
        row = self.folder("Movies/Frozen (2013)")
        real = match_queue.find

        def ignored_meanwhile(folder):
            answer = real(folder)
            MediaFolder.objects.filter(pk=row.pk).update(state="ignored")
            return answer

        with mock.patch.object(match_queue, "find", ignored_meanwhile):
            self.run_queue()
        row.refresh_from_db()
        self.assertEqual((row.state, row.imdb_id), ("ignored", ""))

    def test_choose_type_ignore_and_restore(self):
        row = self.run_one("Movies/Twin (2000)", "a.mkv")
        self.act(row, "match", imdb_id="https://www.imdb.com/title/tt0000011/?ref_=x")
        self.assertEqual((row.state, row.imdb_id), ("matched", "tt0000011"))
        self.act(row, "match", expected=400, imdb_id="11")
        self.act(row, "ignore")
        self.assertEqual(row.state, "ignored")
        self.assertEqual(self.run_queue()["done"], [])
        self.assertTrue(self.act(row, "reset")["pending"])
        self.assertEqual((row.state, row.imdb_id, row.candidates), ("new", "", []))

    def test_typed_id_of_a_stored_title_links_and_then_is_fixed(self):
        item = MediaItem.objects.create(imdb_id="tt0000011", title_en="Twin")
        row = self.folder("Movies/Unknown", "a.mkv")
        data = self.act(row, "match", imdb_id="tt0000011")
        self.assertEqual((data["state"], data["linked_title"]), ("linked", "Twin"))
        self.assertEqual(item.files.count(), 1)
        for action in ("match", "ignore", "reset"):
            self.act(row, action, expected=400, imdb_id="tt0000010")

    def test_needs_a_login(self):
        self.client.force_authenticate(None)
        for response in (self.client.get("/api/match-queue/"),
                         self.client.post("/api/match-queue/step/")):
            self.assertIn(response.status_code, (401, 403))
