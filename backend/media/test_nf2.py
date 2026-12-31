"""NF2: planned moves and deletions, and watchlists from several titles."""
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from . import test_m4, watchlist_text
from .models import (
    Episode, HardDrive, MediaFile, MediaFolder, MediaItem, Season, Watchlist, WatchlistEntry,
)
from .test_m4 import FILM, SHOW

FILE = f"{FILM}/matrix.1080p.mkv"


class PlannedTests(TestCase):
    """HDD1 is the test disk; HDD2 is a second folder plugged in beside it."""

    write, call, items, add_all = (
        test_m4.ScanTests.write, test_m4.ScanTests.call, test_m4.ScanTests.items,
        test_m4.ScanTests.add_all)

    def setUp(self):
        test_m4.ScanTests.setUp(self)
        self.one = self.drive
        self.two = HardDrive.objects.create(label="HDD2", volume_serial="BBBB0002")
        self.other = self.tmp / "disk2"
        (self.other / "Movies").mkdir(parents=True)
        (self.other / "Series").mkdir()
        self.plug(self.root)
        self.add_all()
        self.movie = MediaItem.objects.get_or_create(
            imdb_id="tt0133093", defaults={"title_en": "The Matrix"})[0]
        MediaFolder.objects.filter(relative_path=FILM).update(
            media_item=self.movie, state="linked")
        MediaFile.objects.filter(relative_path=FILE).update(media_item=self.movie)

    def plug(self, root, both=True):
        import json
        drives = [{"root": str(root), "serial": "AAAA0001", "label": "HDD1"}]
        if both and (self.tmp / "disk2").exists():
            drives.append({"root": str(self.tmp / "disk2"), "serial": "BBBB0002", "label": "HDD2"})
        self.list_file.write_text(json.dumps(drives))

    def post(self, url, expected=200, **data):
        response = self.client.post(f"/api/{url}", data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def plan(self, drive, *items):
        return self.post("media-items/plan-move/", ids=[i.id for i in items],
                         hard_drive_id=drive and drive.id)

    def scan(self, drive, action="scan", **data):
        self.drive = drive
        return self.call(action, **data)

    def move(self, path, to=None, copy=False):
        target = self.other / (to or path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((self.root / path).read_bytes())
        if not copy:
            (self.root / path).unlink()

    def record(self):
        return MediaFile.objects.get(media_item=self.movie)

    def test_planning_changes_nothing_but_the_mark(self):
        before = self.record()
        self.assertEqual(self.plan(self.two, self.movie),
                         {"planned": 1, "already": 0, "skipped": 0})
        after = self.record()
        self.assertEqual((after.hard_drive, after.move_to, after.file_path, after.folder),
                         (self.one, self.two, before.file_path, before.folder))
        data = self.client.get(f"/api/media-items/{self.movie.id}/").data
        self.assertEqual(data["files"][0]["move_to"], self.two.id)
        self.assertEqual(self.plan(None, self.movie), {"cancelled": 1})
        self.assertIsNone(self.record().move_to)

    def test_planning_the_drive_it_is_on_clears_the_mark(self):
        self.plan(self.two, self.movie)
        self.assertEqual(self.plan(self.one, self.movie),
                         {"planned": 0, "already": 1, "skipped": 0})
        self.assertIsNone(self.record().move_to)

    def test_scan_of_the_old_drive_first_keeps_the_record(self):
        self.plan(self.two, self.movie)
        self.move(FILE)
        report = self.scan(self.one)
        missing = [f for i in report["items"] for f in i["files"] if f["status"] == "missing"]
        self.assertEqual([f["moving_to"] for f in missing], ["HDD2"])
        record = self.record()
        self.post(f"hard-drives/{self.one.id}/forget/", all=True)
        report = self.scan(self.two)
        self.assertEqual([m["from_drive"] for m in report["moved"]], ["HDD1"])
        self.assertFalse(report["moved"][0]["old_still_there"])
        moved = self.record()
        self.assertEqual(moved.id, record.id)
        self.assertEqual((moved.hard_drive, moved.move_to, moved.missing_since),
                         (self.two, None, None))
        self.assertEqual(moved.folder.drive, self.two)
        self.assertEqual(moved.folder.media_item, self.movie)
        self.assertEqual(report["summary"]["new"], 0)

    def test_scan_of_the_target_first_says_the_old_copy_is_there(self):
        self.plan(self.two, self.movie)
        self.move(FILE, to="Movies/Other name/matrix.1080p.mkv", copy=True)
        report = self.scan(self.two)
        self.assertTrue(report["moved"][0]["old_still_there"])
        self.assertEqual(self.record().relative_path, "Movies/Other name/matrix.1080p.mkv")

    def test_another_size_is_not_taken_for_the_moved_file(self):
        self.plan(self.two, self.movie)
        (self.other / FILE).parent.mkdir(parents=True)
        (self.other / FILE).write_bytes(b"x" * 99)
        report = self.scan(self.two)
        self.assertEqual(report["moved"], [])
        self.assertEqual(self.record().hard_drive, self.one)

    def test_two_possible_files_are_left_to_the_user(self):
        self.plan(self.two, self.movie)
        self.move(FILE, to="Movies/A/matrix.1080p.mkv", copy=True)
        self.move(FILE, to="Movies/B/matrix.1080p.mkv")
        self.assertEqual(self.scan(self.two)["moved"], [])

    def test_episodes_move_and_stay_tied(self):
        show = MediaItem.objects.create(imdb_id="tt7", title_en="Show", media_type="series")
        Season.objects.create(media_item=show, season_number=1)
        folder = MediaFolder.objects.get(relative_path=SHOW)
        folder.media_item = show
        folder.save()
        folder.files.update(media_item=show)
        self.scan(self.one, "add", paths=[SHOW])
        from .episodes import link_series
        link_series(show)
        tied = dict(MediaFile.objects.filter(media_item=show).values_list("id", "episode"))
        self.assertTrue(all(tied.values()))
        self.plan(self.two, show)
        for name in ("S01/Show.S01E01.mkv", "S01/Show.S01E02.mp4"):
            self.move(f"{SHOW}/{name}")
        self.assertEqual(len(self.scan(self.two)["moved"]), 2)
        self.assertEqual(
            dict(MediaFile.objects.filter(media_item=show).values_list("id", "episode")), tied)
        self.assertEqual(Episode.objects.filter(season__media_item=show).count(), 2)

    def test_marked_for_deletion_goes_only_once_the_file_is_gone(self):
        record = self.record()
        self.plan(self.two, self.movie)
        self.post("media-items/mark-files/", file_ids=[record.id], to_delete=True)
        self.assertIsNone(self.record().move_to)
        self.assertEqual(self.scan(self.one)["deleted"], [])
        self.assertTrue(self.record().to_delete)
        (self.root / FILE).unlink()
        self.assertEqual(self.scan(self.one)["deleted"], [{"path": FILE}])
        self.assertFalse(MediaFile.objects.filter(pk=record.pk).exists())
        self.assertTrue(MediaItem.objects.filter(pk=self.movie.pk).exists())

    def test_a_file_only_renamed_or_put_aside_keeps_its_record(self):
        record = self.record()
        self.post("media-items/mark-files/", file_ids=[record.id], to_delete=True)
        for place in ("Movies/Renamed/other.mkv", f"{FILM}/Extras/matrix.1080p.mkv"):
            with self.subTest(place):
                target = self.root / place
                target.parent.mkdir(parents=True, exist_ok=True)
                source = self.root / FILE
                if not source.exists():
                    source = self.root / "Movies/Renamed/other.mkv"
                source.rename(target)
                report = self.scan(self.one)
                self.assertEqual(report["deleted"], [])
                self.assertIn("its record is kept", " ".join(report["warnings"]))
        self.assertTrue(MediaFile.objects.filter(pk=record.pk).exists())

    def test_a_record_typed_by_hand_goes_when_nothing_is_it(self):
        typed = MediaFile.objects.create(
            media_item=self.movie, hard_drive=self.one, file_name="never.mkv",
            file_path="Q:/nowhere/never.mkv", to_delete=True)
        self.scan(self.one)
        self.assertFalse(MediaFile.objects.filter(pk=typed.pk).exists())

    def test_a_drive_that_cannot_be_read_deletes_nothing(self):
        import shutil
        record = self.record()
        self.post("media-items/mark-files/", file_ids=[record.id], to_delete=True)
        shutil.rmtree(self.root / "Movies")
        self.assertEqual(self.scan(self.one)["deleted"], [])
        self.assertTrue(MediaFile.objects.filter(pk=record.pk).exists())

    def test_marks_survive_an_edit_and_skip_files_for_deletion(self):
        record = self.record()
        self.post("media-items/mark-files/", file_ids=[record.id], to_delete=True)
        self.assertEqual(self.plan(self.two, self.movie),
                         {"planned": 0, "already": 0, "skipped": 1})
        response = self.client.patch(
            f"/api/media-items/{self.movie.id}/",
            {"file_payloads": [{"id": record.id, "file_path": record.file_path,
                                "hard_drive_id": self.one.id}]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(self.record().to_delete)
        self.post("media-items/mark-files/", file_ids=[record.id], to_delete=False)
        self.assertFalse(self.record().to_delete)


class ListTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.list = Watchlist.objects.create(name="Weekend")
        self.heat = MediaItem.objects.create(
            imdb_id="tt0113277", title_en="Heat", year=1995, watch_status="watched")
        self.runner = MediaItem.objects.create(
            imdb_id="tt1856101", title_en="Blade Runner 2049", year=2017)
        self.found = {}
        patch = mock.patch.object(watchlist_text, "_search", self.search)
        patch.start()
        self.addCleanup(patch.stop)

    def search(self, title, year, kind):
        rows = self.found.get(title, [])
        if isinstance(rows, Exception):
            raise rows
        return {r["imdb_id"]: r for r in rows}

    def candidate(self, imdb_id, title, year, media_type="movie"):
        return {"imdb_id": imdb_id, "title": title, "year": year, "media_type": media_type,
                "approx_match_score": 0.9}

    def post(self, url, expected=200, **data):
        response = self.client.post(f"/api/watchlists/{url}", data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def match(self, line, **data):
        return self.post("match-line/", line=line, **data)

    def test_catalog_first(self):
        for line in ("Heat", "heat (1995)", "Heat 1996", "tt0113277",
                     "https://www.imdb.com/title/tt0113277/", "Heat tt0113277"):
            with self.subTest(line):
                self.assertEqual(self.match(line)["item_id"], str(self.heat.id))
        self.assertEqual(self.match("Blade Runner 2049")["item_id"], str(self.runner.id))
        self.assertEqual(self.match("Heat (2013)", search=False)["item_id"], "")

    def test_a_new_id_is_named_by_imdb_search(self):
        self.found["tt0000042"] = [self.candidate("tt0000042", "Found", 2001, "series")]
        row = self.match("tt0000042")
        self.assertEqual((row["imdb_id"], row["title"], row["year"], row["media_type"]),
                         ("tt0000042", "Found", 2001, "series"))
        row = self.match("tt0000043")
        self.assertEqual((row["imdb_id"], row["title"], row["candidates"]),
                         ("tt0000043", "tt0000043", []))

    def test_two_titles_of_one_name_are_left_to_the_user(self):
        other = MediaItem.objects.create(imdb_id="tt1", title_en="Heat", year=1986)
        row = self.match("Heat")
        self.assertEqual(row["item_id"], "")
        self.assertEqual({o["id"] for o in row["options"]}, {str(self.heat.id), str(other.id)})
        self.assertEqual(self.match("Heat 1995")["item_id"], str(self.heat.id))

    def test_imdb_search_accepts_only_a_clear_match(self):
        self.found["Alien"] = [self.candidate("tt0078748", "Alien", 1979),
                               self.candidate("tt2", "Aliens", 1986)]
        row = self.match("Alien 1979")
        self.assertEqual((row["imdb_id"], row["year"], row["item_id"]), ("tt0078748", 1979, ""))
        self.found["Twins"] = [self.candidate("tt3", "Twins", 1988),
                               self.candidate("tt4", "Twins", 2005)]
        row = self.match("Twins")
        self.assertEqual((row["imdb_id"], len(row["candidates"])), ("", 2))
        self.assertEqual(self.match("Twins (1988)")["imdb_id"], "tt3")
        self.assertEqual(MediaItem.objects.count(), 2)  # nothing was saved

    def test_an_imdb_result_already_owned_is_that_title(self):
        self.found["Heat: Director's Cut"] = [
            self.candidate("tt0113277", "Heat: Director's Cut", 1995)]
        self.assertEqual(self.match("Heat: Director's Cut")["item_id"], str(self.heat.id))

    def test_a_failed_search_still_gives_a_row(self):
        self.found["Nothing"] = RuntimeError("blocked")
        row = self.match("Nothing")
        self.assertEqual((row["title"], row["error"]), ("Nothing", "IMDb search failed."))

    def test_add_lines_makes_placeholders_once(self):
        rows = [
            {"item_id": str(self.heat.id)},
            {"title": "Unknown Film", "year": 2020, "media_type": "movie", "imdb_id": ""},
            {"title": "Unknown Film", "year": 2020},
            {"title": "A Show", "imdb_id": "TT0000009", "media_type": "series"},
            {"imdb_id": "tt0000010"},
            {"title": "Blade", "imdb_id": "tt1856101"},
        ]
        result = self.post(f"{self.list.id}/add-lines/", rows=rows)
        self.assertEqual(result, {"added": 5, "created": 3})
        unknown = MediaItem.objects.get(title_en="Unknown Film")
        self.assertTrue(unknown.imdb_id.startswith("local-"))
        self.assertEqual(MediaItem.objects.get(imdb_id="tt0000009").media_type, "series")
        self.assertEqual(MediaItem.objects.get(imdb_id="tt0000010").title_en, "tt0000010")
        self.heat.refresh_from_db()
        self.assertEqual(self.heat.watch_status, "unwatched")
        again = self.post(f"{self.list.id}/add-lines/", rows=rows)
        self.assertEqual(again, {"added": 0, "created": 0})

    def test_add_lines_is_all_or_nothing(self):
        for bad in ({"title": "X", "imdb_id": "abc"}, {"item_id": "999999"},
                    {"title": "  "}, {"title": "X", "media_type": "song"}):
            with self.subTest(bad):
                self.post(f"{self.list.id}/add-lines/", 400,
                          rows=[{"title": "Fine"}, bad])
                self.assertFalse(MediaItem.objects.filter(title_en="Fine").exists())
        self.assertEqual(WatchlistEntry.objects.count(), 0)

    def test_add_several_titles(self):
        WatchlistEntry.objects.create(
            watchlist=self.list, media_item=self.runner,
            added_at="2020-01-01T00:00:00Z")
        result = self.post(f"{self.list.id}/add/", media_ids=[self.heat.id, self.runner.id])
        self.assertEqual(result, {"added": 1})
        self.assertEqual(WatchlistEntry.objects.count(), 2)
        self.post("999/add/", 404, media_ids=[self.heat.id])
