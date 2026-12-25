"""M4: scanning a drive and adding what was ticked."""
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from .library_scan import parse_episode, parse_name
from .models import HardDrive, MediaFile, MediaFolder, MediaItem

FILM = "Movies/The Matrix (1999) tt0133093"
SHOW = "Series/Show (2020)"


class NameTests(SimpleTestCase):
    def test_folder_and_file_names(self):
        cases = {
            "A Star Is Born (1976) - tt0075265": ("A Star Is Born", 1976, "tt0075265"),
            "The Rose (1979) [R,7,Drama] tt0079826": ("The Rose", 1979, "tt0079826"),
            "Spider-Man-- Brand New Day (2026) tt22084616":
                ("Spider-Man: Brand New Day", 2026, "tt22084616"),
            "MobLand (2024- )": ("MobLand", 2024, ""),
            "The West Wing (1999-2006)": ("The West Wing", 1999, ""),
            "East.of.Eden.2026.S01.1080p.NF.WEB-DL-GRP": ("East of Eden", 2026, ""),
            "The.West.Wing.S01.720p.BluRay.x264-BORDURE": ("The West Wing", None, ""),
            "2001.A.Space.Odyssey.1968.720p": ("2001 A Space Odyssey", 1968, ""),
            "1917 (2019)": ("1917", 2019, ""),
            "Bamdad-e Khomar": ("Bamdad-e Khomar", None, ""),
        }
        for name, expected in cases.items():
            with self.subTest(name):
                self.assertEqual(parse_name(name), expected)

    def test_episodes(self):
        cases = [
            ("Show.S01E05.1080p", [], (1, 5, None)),
            ("show-khmar-s2-e1-site", [], (2, 1, None)),
            ("Show.S01E01E02", [], (1, 1, 2)),
            ("Show.S01E01-E02.720p", [], (1, 1, 2)),
            ("Show 1x03", [], (1, 3, None)),
            ("05 - Pilot", ["Show", "Season 3"], (3, 5, None)),
            ("Episode 7", ["Show", "Specials"], (0, 7, None)),
            ("Show.S02E01", ["Show", "S01"], (2, 1, None)),  # the file name wins
            ("Making of", ["Show"], (None, None, None)),
        ]
        for stem, folders, expected in cases:
            with self.subTest(stem):
                self.assertEqual(parse_episode(stem, folders), expected)


class ScanTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "disk"
        self.write(f"{FILM}/matrix.1080p.mkv", 100)
        self.write(f"{FILM}/matrix.1080p.srt", 5)
        self.write(f"{FILM}/matrix-sample.mkv", 6)
        self.write(f"{FILM}/Extras/making.mkv", 7)
        self.write(f"{SHOW}/S01/Show.S01E01.mkv", 201)
        self.write(f"{SHOW}/S01/Show.S01E02.mp4", 202)
        self.write("Series/Loose.S01E01.avi", 300)
        self.write("Series/link.zip", 1)
        self.list_file = self.tmp / "volumes.json"
        self.plug(self.root)
        env = mock.patch.dict(os.environ, {"MEDIA_FAKE_VOLUMES": str(self.list_file)})
        env.start()
        self.addCleanup(env.stop)
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")

    def write(self, path, size):
        full = self.root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(b"x" * size)

    def plug(self, root):
        self.list_file.write_text(json.dumps(
            [{"root": str(root), "serial": "AAAA0001", "label": "HDD1"}]))

    def call(self, action, expected=200, **data):
        response = self.client.post(
            f"/api/hard-drives/{self.drive.id}/{action}/", data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def items(self, result):
        return {i["path"]: i for i in result["items"]}

    def add_all(self):
        return self.call("add", paths=list(self.items(self.call("scan"))))

    def test_scan_lists_and_adds_nothing(self):
        result = self.call("scan")
        self.assertEqual(sorted(self.items(result)),
                         [FILM, "Series/Loose.S01E01.avi", SHOW])
        self.assertEqual(result["summary"],
                         {"folders": 3, "files": 4, "new": 4, "added": 0, "missing": 0})
        self.assertEqual(sorted(s["reason"] for s in result["skipped"]),
                         ["archive or disc image, not opened",
                          "in an extras or sample folder", "sample"])
        self.assertTrue(self.items(result)["Series/Loose.S01E01.avi"]["loose"])
        self.assertEqual(MediaFile.objects.count(), 0)
        self.assertEqual(MediaFolder.objects.count(), 0)

    def test_add_ticked_only_and_twice_makes_no_duplicates(self):
        result = self.call("add", paths=[SHOW])
        self.assertEqual(result["done"], {"added": 2, "matched": 0, "not_found": []})
        folder = MediaFolder.objects.get()
        self.assertEqual((folder.relative_path, folder.kind, folder.parsed_title,
                          folder.parsed_year, folder.state),
                         (SHOW, "series", "Show", 2020, "new"))
        record = MediaFile.objects.get(file_name="Show.S01E02.mp4")
        self.assertEqual((record.season_number, record.episode_number,
                          record.file_size_bytes), (1, 2, 202))
        self.assertEqual(record.file_path,
                         str(self.root / SHOW / "S01" / "Show.S01E02.mp4"))
        self.add_all()
        self.add_all()
        self.assertEqual(MediaFile.objects.count(), 4)
        self.assertEqual(MediaFolder.objects.count(), 3)
        self.assertEqual(MediaFolder.objects.get(relative_path=FILM).imdb_id, "tt0133093")

    def test_folder_renamed_with_an_id_is_matched_again(self):
        self.call("add", paths=[SHOW])
        MediaFolder.objects.update(state="not_found")
        (self.root / SHOW).rename(self.root / "Series/Show tt0903747")
        self.call("add", paths=["Series/Show tt0903747"])
        folder = MediaFolder.objects.get()
        self.assertEqual((folder.state, folder.imdb_id), ("new", "tt0903747"))

    def test_rescan_finds_new_and_missing(self):
        self.add_all()
        (self.root / SHOW / "S01" / "Show.S01E01.mkv").unlink()
        self.write(f"{SHOW}/S01/Show.S01E03.mkv", 203)
        result = self.call("scan")
        self.assertEqual(self.items(result)[SHOW]["status"], "partial")
        self.assertEqual((result["summary"]["new"], result["summary"]["missing"]), (1, 1))
        gone = MediaFile.objects.get(file_name="Show.S01E01.mkv")
        self.assertIsNotNone(gone.missing_since)
        self.write(f"{SHOW}/S01/Show.S01E01.mkv", 201)  # it is back
        self.call("scan")
        gone.refresh_from_db()
        self.assertIsNone(gone.missing_since)

    def test_absent_folder_or_drive_marks_nothing(self):
        self.add_all()
        shutil.rmtree(self.root / "Series")
        result = self.call("scan")
        self.assertIn('No "Series" folder on this drive.', result["warnings"])
        self.assertFalse(MediaFile.objects.filter(missing_since__isnull=False).exists())
        self.plug(self.tmp / "unplugged")
        self.assertEqual(self.call("scan", 400)["error"], "That drive is not connected.")

    def test_renamed_folder_keeps_its_row_and_records(self):
        self.add_all()
        folder = MediaFolder.objects.get(relative_path=SHOW)
        ids = set(folder.files.values_list("id", flat=True))
        os.rename(self.root / SHOW, self.root / "Series/Show (2020-2021)")
        result = self.call("add", paths=["Series/Show (2020-2021)"])
        self.assertEqual(result["done"], {"added": 0, "matched": 2, "not_found": []})
        folder.refresh_from_db()
        self.assertEqual(folder.relative_path, "Series/Show (2020-2021)")
        self.assertTrue(folder.present)
        self.assertEqual(set(folder.files.values_list("id", flat=True)), ids)
        self.assertEqual(result["summary"]["missing"], 0)

    def test_old_record_is_adopted_and_links_the_folder(self):
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix")
        old = MediaFile.objects.create(
            media_item=item, file_name="Matrix.1080p.mkv", file_path="X:\\old",
            file_size_bytes=100, version_tag="remastered")
        result = self.call("add", paths=[FILM])
        self.assertEqual(result["done"]["matched"], 1)
        old.refresh_from_db()
        self.assertEqual((old.relative_path, old.hard_drive, old.version_tag),
                         (f"{FILM}/matrix.1080p.mkv", self.drive, "remastered"))
        folder = MediaFolder.objects.get()
        self.assertEqual((folder.media_item, folder.state), (item, "linked"))
        self.assertEqual(self.items(result)[FILM]["linked_title"], "The Matrix")
        self.write(f"{FILM}/matrix.720p.mkv", 90)  # a later file joins the title
        self.call("add", paths=[FILM])
        self.assertEqual(item.files.count(), 2)

    def test_old_record_with_another_size_is_left_alone(self):
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix")
        MediaFile.objects.create(
            media_item=item, file_name="matrix.1080p.mkv", file_path="x",
            file_size_bytes=999, hard_drive=self.drive)
        self.assertEqual(self.call("add", paths=[FILM])["done"]["added"], 1)

    def test_new_drive_letter_updates_paths(self):
        self.add_all()
        moved = self.tmp / "other-letter"
        os.rename(self.root, moved)
        self.plug(moved)
        self.assertEqual(self.call("scan")["summary"]["added"], 4)
        record = MediaFile.objects.get(file_name="matrix.1080p.mkv")
        self.assertTrue(record.file_path.startswith(str(moved)))

    def test_nothing_ticked_and_other_computers_are_refused(self):
        self.call("add", 400, paths=[])
        for action in ("scan", "add"):
            response = self.client.post(
                f"/api/hard-drives/{self.drive.id}/{action}/", {}, format="json",
                REMOTE_ADDR="192.168.1.20")
            self.assertEqual(response.status_code, 403)

    def test_removing_the_drive_drops_unlinked_files(self):
        self.add_all()
        self.assertEqual(self.client.delete(
            f"/api/hard-drives/{self.drive.id}/").status_code, 204)
        self.assertEqual((MediaFile.objects.count(), MediaFolder.objects.count()), (0, 0))

    def test_added_files_are_tied(self):
        """M7: files added to a linked folder are tied to episodes."""
        item = MediaItem.objects.create(
            imdb_id="tt0000001", title_en="Show", media_type="series")
        season = item.seasons.create(season_number=1, title="Season 1")
        self.call("add", paths=[SHOW])
        folder = MediaFolder.objects.get()
        folder.media_item, folder.state = item, "linked"
        folder.save()
        self.write(f"{SHOW}/S01/Show.S01E03.mkv", 203)
        self.call("add", paths=[SHOW])
        self.assertEqual(sorted(season.episodes.values_list("episode_number", flat=True)),
                         [1, 2, 3])
