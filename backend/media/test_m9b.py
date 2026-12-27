"""M9b: Persian and English subtitles kept beside the videos."""
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from . import library_scan, subtitles
from .models import HardDrive, MediaFile, MediaItem

PERSIAN = "1\n00:00:01,000 --> 00:00:03,000\nچه کسی گفت که ژاله پشت در گم شده؟\n"
ARABIC = "1\n00:00:01,000 --> 00:00:03,000\nمن قال إن الباب مفتوح الآن؟\n"
ENGLISH = ("1\n00:00:01,000 --> 00:00:03,000\n<i>What are you doing with that? "
           "This is not the time, and you have to go.</i>\n")
FRENCH = ("1\n00:00:01,000 --> 00:00:03,000\nQu'est-ce que tu fais avec ça ? "
          "Ce n'est pas le moment, il faut partir maintenant.\n")


class LanguageTests(SimpleTestCase):
    def test_from_the_name(self):
        video = "Film.2020.1080p"
        for name, lang in [
            (f"{video}.eng", "en"), (f"{video}.Eng", "en"), (f"{video}.en.forced", "en"),
            (f"{video}.per.1", "fa"), (f"{video}.fa", "fa"), (f"{video}.eng.srt", "en"),
            (f"{video}.Farsi.Sub.Film2Media", "fa"), (video, None), (f"{video}-roen", None),
            ("Other.Release.2020.WEB.Persian", "fa"), ("2_English", "en"),
        ]:
            with self.subTest(name=name):
                self.assertEqual(subtitles.name_language(name, video), lang)

    def test_a_title_is_not_a_language(self):
        self.assertIsNone(subtitles.name_language(
            "Persian Lessons (2020)", "Persian Lessons (2020)"))
        self.assertIsNone(subtitles.name_language("The.English.Patient.1996.1080p"))
        self.assertEqual(subtitles.name_language(
            "Persian.Lessons.2020.eng", "Persian.Lessons.2020"), "en")

    def test_from_the_text(self):
        for data, lang in [
            (PERSIAN.encode("utf-8"), "fa"), (PERSIAN.encode("utf-8-sig"), "fa"),
            (PERSIAN.encode("utf-16"), "fa"), (PERSIAN.replace("\u06cc", "\u064a").encode("cp1256"), "fa"),
            (ENGLISH.encode(), "en"), (ARABIC.encode(), None),
            (FRENCH.encode("cp1252"), None), (b"\x00\x01\x02" * 100, None), (b"", None),
        ]:
            with self.subTest(data=data[:40]):
                self.assertEqual(subtitles.text_language(data), lang)

    def test_a_cut_character_does_not_change_the_encoding(self):
        data = (PERSIAN * 3).encode("utf-8")
        cut = data[:data.rindex("گ".encode()) + 1]
        self.assertEqual(subtitles.text_language(cut), "fa")


class ScanTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "disk"
        (self.root / "Movies").mkdir(parents=True)
        (self.root / "Series").mkdir()
        listing = self.tmp / "volumes.json"
        listing.write_text(json.dumps(
            [{"root": str(self.root), "serial": "AAAA0001", "label": "HDD1"}]))
        env = mock.patch.dict(os.environ, {"MEDIA_FAKE_VOLUMES": str(listing)})
        env.start()
        self.addCleanup(env.stop)
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")

    def write(self, path, text="video"):
        full = self.root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

    def add(self, *folders):
        return library_scan.add(self.drive, list(folders))

    def found(self, path):
        record = MediaFile.objects.get(relative_path=path)
        return {e["name"]: e["langs"] for e in record.subtitle_files}

    def has(self, path):
        return subtitles.available(MediaFile.objects.get(relative_path=path))

    def test_beside_the_video_and_in_subs(self):
        self.write("Movies/A/A.mkv")
        self.write("Movies/A/A.eng.srt", "x")
        self.write("Movies/A/Subs/something.srt", PERSIAN)
        self.write("Movies/A/notes.txt", PERSIAN)
        self.add("Movies/A")
        self.assertEqual(self.found("Movies/A/A.mkv"),
                         {"A.eng.srt": ["en"], "Subs/something.srt": ["fa"]})
        self.assertEqual(self.has("Movies/A/A.mkv"), {"fa": True, "en": True})

    def test_a_film_with_one_video_takes_any_name(self):
        self.write("Movies/A/Film.2020.mkv")
        self.write("Movies/A/Another.Release.2020.BluRay.srt", PERSIAN)
        self.write("Movies/A/Subs/English/1.srt", "x")
        self.add("Movies/A")
        self.assertEqual(self.has("Movies/A/Film.2020.mkv"), {"fa": True, "en": True})

    def test_two_films_in_one_folder_go_by_name(self):
        self.write("Movies/Two/Alien.mkv")
        self.write("Movies/Two/Alien 2.mkv")
        self.write("Movies/Two/Alien 2.fa.srt", "x")
        self.write("Movies/Two/unrelated.en.srt", "x")
        self.add("Movies/Two")
        self.assertEqual(self.found("Movies/Two/Alien.mkv"), {})
        self.assertEqual(self.found("Movies/Two/Alien 2.mkv"), {"Alien 2.fa.srt": ["fa"]})

    def test_loose_films_only_by_name(self):
        self.write("Movies/One.mkv")
        self.write("Movies/One.per.srt", "x")
        self.write("Movies/stray.en.srt", "x")
        self.write("Movies/Subs/stray.fa.srt", "x")
        self.add("Movies/One.mkv")
        self.assertEqual(self.found("Movies/One.mkv"), {"One.per.srt": ["fa"]})

    def test_episodes(self):
        base = "Series/Show"
        for n in (1, 2):
            self.write(f"{base}/S01/Show.S01E0{n}.mkv")
        self.write(f"{base}/S01/Other.name.s01e01.720p.fa.srt", "x")
        self.write(f"{base}/S01/Show.S01E02.srt", ENGLISH)
        self.write(f"{base}/S01/Show.S02E01.fa.srt", "x")  # another season
        self.write(f"{base}/S01/no-number.fa.srt", "x")  # which episode?
        self.write(f"{base}/Subs/S01E02.fa.srt", "x")  # at the series' root
        self.add(base)
        self.assertEqual(self.has(f"{base}/S01/Show.S01E01.mkv"), {"fa": True, "en": False})
        self.assertEqual(self.has(f"{base}/S01/Show.S01E02.mkv"), {"fa": True, "en": True})

    def test_a_folder_per_episode_inside_subs(self):
        base = "Series/Show/S01"
        for n in (1, 2):
            self.write(f"{base}/Show.S01E0{n}.mkv")
        self.write(f"{base}/Subs/Show.S01E02/2_English.srt", "x")
        self.add("Series/Show")
        self.assertEqual(self.has(f"{base}/Show.S01E01.mkv"), {"fa": False, "en": False})
        self.assertEqual(self.has(f"{base}/Show.S01E02.mkv"), {"fa": False, "en": True})

    def test_a_single_episode_does_not_take_another_seasons_subtitles(self):
        self.write("Series/With Love/With_Love_-_S02E04.mkv")
        self.write("Series/With Love/With.Love.S01E01.srt", PERSIAN)
        self.write("Series/With Love/With_Love_-_S02E04.eng.srt", "x")
        self.add("Series/With Love")
        self.assertEqual(self.has("Series/With Love/With_Love_-_S02E04.mkv"),
                         {"fa": False, "en": True})

    def test_vobsub(self):
        self.write("Movies/A/A.mkv")
        self.write("Movies/A/A.idx", "# VobSub\nid: en, index: 0\nid: fa, index: 1\n")
        self.write("Movies/A/A.sub", b"\x00\x00\x01\xba")
        self.add("Movies/A")
        self.assertEqual(self.found("Movies/A/A.mkv"), {"A.idx": ["en", "fa"]})

    def test_a_scan_finds_new_and_removed_subtitles(self):
        self.write("Movies/A/A.mkv")
        self.add("Movies/A")
        self.assertEqual(self.has("Movies/A/A.mkv"), {"fa": False, "en": False})
        self.write("Movies/A/A.fa.srt", "x")
        library_scan.scan(self.drive)
        self.assertTrue(self.has("Movies/A/A.mkv")["fa"])
        (self.root / "Movies/A/A.fa.srt").unlink()
        library_scan.scan(self.drive)
        self.assertFalse(self.has("Movies/A/A.mkv")["fa"])

    def test_a_missing_video_keeps_what_it_had(self):
        self.write("Movies/A/A.mkv")
        self.write("Movies/A/A.fa.srt", "x")
        self.add("Movies/A")
        (self.root / "Movies/A/A.mkv").unlink()
        (self.root / "Movies/A/A.fa.srt").unlink()
        library_scan.scan(self.drive)
        self.assertTrue(self.has("Movies/A/A.mkv")["fa"])

    def test_an_unreadable_subs_folder_keeps_what_it_had(self):
        self.write("Movies/A/A.mkv")
        self.write("Movies/A/Subs/a.fa.srt", "x")
        self.add("Movies/A")
        real = os.scandir

        def broken(path):
            if str(path).endswith("Subs"):
                raise OSError("no")
            return real(path)

        with mock.patch("os.scandir", broken):
            library_scan.scan(self.drive)
        self.assertTrue(self.has("Movies/A/A.mkv")["fa"])

    def title(self, media_type="movie"):
        self.write("Movies/A/A.mkv")
        self.write("Movies/A/A.fa.srt", "x")
        self.add("Movies/A")
        item = MediaItem.objects.create(
            imdb_id="tt0133093", title_en="A", media_type=media_type)
        MediaFile.objects.update(media_item=item)
        return item, MediaFile.objects.get()

    def tick(self, item, file, expected=200, **data):
        response = self.client.post(
            f"/api/media-items/{item.pk}/subtitle-tick/",
            {"file": file.pk, **data}, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def test_a_tick_wins_and_a_scan_keeps_it(self):
        item, file = self.title()
        data = self.tick(item, file, lang="fa", has=False)
        self.assertEqual(data["files"][0]["subtitles"], {"fa": False, "en": False})
        self.tick(item, file, lang="en", has=True)
        library_scan.scan(self.drive)
        self.assertEqual(self.has("Movies/A/A.mkv"), {"fa": False, "en": True})
        data = self.tick(item, file, lang="fa", has=None)  # back to automatic
        self.assertEqual(data["files"][0]["subtitle_ticks"], {"en": True})
        self.assertTrue(data["files"][0]["subtitles"]["fa"])

    def test_bad_ticks(self):
        item, file = self.title()
        self.tick(item, file, 400, lang="de", has=True)
        self.tick(item, file, 400, lang="fa", has="yes")
        self.tick(item, file, 400, lang="fa")
        other = MediaItem.objects.create(imdb_id="tt0000001", title_en="B")
        self.tick(other, file, 400, lang="fa", has=True)
        self.client.force_authenticate(None)
        response = self.client.post(
            f"/api/media-items/{item.pk}/subtitle-tick/",
            {"file": file.pk, "lang": "fa", "has": True}, format="json")
        self.assertIn(response.status_code, (401, 403))

    def test_editing_the_title_keeps_ticks_and_moving_the_file_forgets_names(self):
        item, file = self.title()
        self.tick(item, file, lang="en", has=True)
        url = f"/api/media-items/{item.pk}/"
        payload = {"id": str(file.pk), "file_path": file.file_path,
                   "hard_drive_id": self.drive.pk,
                   "subtitle_ticks": {}, "subtitle_files": []}
        response = self.client.patch(url, {"file_payloads": [payload]}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.has("Movies/A/A.mkv"), {"fa": True, "en": True})
        payload["file_path"] = "E:\\elsewhere\\A.mkv"
        self.client.patch(url, {"file_payloads": [payload]}, format="json")
        file.refresh_from_db()
        self.assertEqual((file.subtitle_files, file.subtitle_ticks), ([], {"en": True}))

    def test_the_offline_copy_has_the_subtitles(self):
        self.title()
        data = self.client.get("/api/snapshot/").data
        self.assertEqual(data["media"][0]["files"][0]["subtitles"], {"fa": True, "en": False})

    def test_renaming_and_undoing_keep_them(self):
        self.write("Movies/A.mkv")
        self.write("Movies/A.fa.srt", "x")
        self.add("Movies/A.mkv")
        item = MediaItem.objects.create(
            imdb_id="tt0133093", title_en="The Matrix", year=1999,
            imdb_genres={"genres": ["Action"]})
        MediaFile.objects.update(media_item=item, subtitle_ticks={"en": True})
        folder = MediaFile.objects.get().folder
        folder.media_item, folder.state = item, "linked"
        folder.save()

        def check():
            record = MediaFile.objects.get()
            beside = (self.root / record.relative_path).parent
            for entry in record.subtitle_files:
                self.assertTrue((beside / entry["name"]).is_file(), entry)
            self.assertEqual(subtitles.available(record), {"fa": True, "en": True})
            return record.relative_path

        rows = self.client.get("/api/rename/", {"drive": self.drive.id}).data["rows"]
        done = self.client.post("/api/rename/apply/", {
            "drive": self.drive.id,
            "rows": [{"folder": r["folder"], "token": r["token"]} for r in rows]},
            format="json").data
        self.assertEqual([r["ok"] for r in done["results"]], [True], done)
        self.assertNotEqual(check(), "Movies/A.mkv")
        response = self.client.post("/api/rename/undo/", {"batch": done["batch"]},
                                    format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(check(), "Movies/A.mkv")
