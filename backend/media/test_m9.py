"""M9: the folders of one title become one folder, and back again."""
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from . import rename, test_m8
from .models import FileOperation, HardDrive, MediaFile, MediaFolder, MediaItem

FILM_NEW = "The Matrix (1999) [R,8.7,Cyberpunk,Action,Sci-Fi] tt0133093"
WEST = "The West Wing (1999-2006) [TV14,8.9,Drama] tt0200276"


class MergeTests(TestCase):
    write = test_m8.RenameTests.write
    link = test_m8.RenameTests.link
    paths = test_m8.RenameTests.paths
    preview = test_m8.RenameTests.preview
    rows = test_m8.RenameTests.rows
    apply = test_m8.RenameTests.apply
    undo = test_m8.RenameTests.undo
    add = test_m8.RenameTests.add
    scan = test_m8.RenameTests.scan
    assert_records_match_disk = test_m8.RenameTests.assert_records_match_disk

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

    def tree(self):
        """Every folder, and every file with its contents."""
        return sorted(
            (p.relative_to(self.root).as_posix(), "" if p.is_dir() else p.read_text())
            for p in self.root.rglob("*"))

    def files(self):
        return {path: text for path, text in self.tree() if (self.root / path).is_file()}

    def linked(self, item, *paths, extra=()):
        for path in extra:
            self.write(path)
        item.save()
        for path in paths:
            self.add(path)
            folder = MediaFolder.objects.get(relative_path=path)
            folder.media_item, folder.state = item, "linked"
            folder.save()
            folder.files.update(media_item=item)
        return item

    def west(self):
        item = test_m8.title(media_type="series", title_en="The West Wing", year=1999,
                     end_year=2006, mpa_rating="TV-14", imdb_rating=8.9,
                     imdb_id="tt0200276", imdb_genres={"genres": ["Drama"]})
        release = "Series/The.West.Wing.S01.720p-GRP"
        second = "Series/West Wing"
        loose = "Series/The West Wing S01E05 1080p.mkv"
        return self.linked(item, release, second, loose, extra=[
            f"{release}/The.West.Wing.S01E01.mkv", f"{release}/The.West.Wing.S01E02.mkv",
            f"{release}/Info.NFO", f"{release}/Sample/sample.mkv",
            f"{second}/Season 2/West.Wing.S02E01.mkv", f"{second}/Season 2/Subs/e1.srt",
            f"{second}/Info.NFO", loose, "Series/The West Wing S01E05 1080p.en.srt",
            "Series/unrelated.txt"])

    def one(self):
        (row,) = self.preview()["rows"]
        return row

    def test_folders_and_a_loose_video_become_one_and_undo_restores(self):
        self.west()
        before, records = self.tree(), self.paths()
        folders = sorted(MediaFolder.objects.values_list("relative_path", "present"))
        owners = sorted(MediaFile.objects.values_list("relative_path", "folder_id"))
        row = self.one()
        self.assertEqual((row["status"], row["merge"], row["new_name"]),
                         ("ready", True, WEST))
        self.assertNotIn("steps", row)
        self.assertEqual(self.tree(), before)
        done = self.apply([row])
        self.assertTrue(done["results"][0]["ok"], done)

        base = f"Series/{WEST}"
        files = self.files()
        for path in ["S01/The.West.Wing.S01E01.mkv", "S01/The.West.Wing.S01E02.mkv",
                     "S01/The West Wing S01E05 1080p.mkv",
                     "S01/The West Wing S01E05 1080p.en.srt",
                     "S01/Sample/sample.mkv", "S02/West.Wing.S02E01.mkv",
                     "S02/Subs/e1.srt"]:
            self.assertIn(f"{base}/{path}", files)
        self.assertEqual({files[f"{base}/S01/Info.NFO"], files[f"{base}/Info.NFO"]},
                         {"Series/The.West.Wing.S01.720p-GRP/Info.NFO",
                          "Series/West Wing/Info.NFO"})
        self.assertIn("Series/unrelated.txt", files)
        self.assertEqual(sorted(os.listdir(self.root / "Series")), [WEST, "unrelated.txt"])
        self.assert_records_match_disk()
        kept = MediaFolder.objects.get(present=True)
        self.assertEqual(kept.relative_path, base)
        self.assertEqual(set(MediaFile.objects.values_list("folder_id", flat=True)),
                         {kept.pk})
        self.assertEqual(self.preview()["rows"], [])
        scan = self.client.post(f"/api/hard-drives/{self.drive.id}/scan/").data
        self.assertEqual((scan["summary"]["new"], scan["summary"]["missing"]), (0, 0))

        self.assertEqual(self.undo(done["batch"])["errors"], [])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.paths(), records)
        self.assertEqual(sorted(MediaFile.objects.values_list(
            "relative_path", "folder_id")), owners)
        self.assertEqual(sorted(MediaFolder.objects.filter(present=True).values_list(
            "relative_path", "present")), folders)

    def film(self):
        main = "Movies/The Matrix (1999) - tt0133093"
        other = "Movies/Matrix 4K"
        return self.linked(test_m8.title(), main, other, extra=[
            f"{main}/matrix.mkv", f"{main}/matrix.srt", f"{main}/matrix-extra.mkv",
            f"{other}/matrix.mkv", f"{other}/matrix.srt", f"{other}/matrix.en.srt"])

    def test_the_same_names_get_a_number_with_their_subtitles(self):
        self.film()
        before = self.tree()
        row = self.one()
        self.assertIn("video files", row["warnings"][0])
        done = self.apply([row])
        self.assertTrue(done["results"][0]["ok"], done)
        base = f"Movies/{FILM_NEW}"
        main = "Movies/The Matrix (1999) - tt0133093"
        files = self.files()
        self.assertEqual(files[f"{base}/matrix.mkv"], f"{main}/matrix.mkv")
        self.assertEqual(files[f"{base}/matrix (2).mkv"], "Movies/Matrix 4K/matrix.mkv")
        self.assertEqual(files[f"{base}/matrix (2).en.srt"],
                         "Movies/Matrix 4K/matrix.en.srt")
        self.assertEqual(files[f"{base}/matrix (2).srt"], "Movies/Matrix 4K/matrix.srt")
        self.assert_records_match_disk()
        self.undo(done["batch"])
        self.assertEqual(self.tree(), before)

    def test_the_folder_with_the_standard_name_stays_but_the_main_keeps_names(self):
        main, other = "Movies/Big", f"Movies/{FILM_NEW}"
        self.linked(test_m8.title(), main, other, extra=[
            f"{main}/a.mkv", f"{main}/b.mkv", f"{other}/a.mkv"])
        before = self.tree()
        done = self.apply([self.one()])
        self.assertTrue(done["results"][0]["ok"], done)
        files = self.files()
        self.assertEqual(files[f"{other}/a.mkv"], f"{main}/a.mkv")
        self.assertEqual(files[f"{other}/a (2).mkv"], f"{other}/a.mkv")
        self.assert_records_match_disk()
        self.assertEqual(self.undo(done["batch"])["errors"], [])
        self.assertEqual(self.tree(), before)

    def test_loose_videos_get_a_new_folder(self):
        self.linked(test_m8.title(), "Movies/matrix.mkv",
                    extra=["Movies/matrix.mkv", "Movies/matrix.srt"])
        before = self.tree()
        row = self.one()
        self.assertEqual((row["status"], row["removed"]), ("ready", []))
        done = self.apply([row])
        self.assertTrue(done["results"][0]["ok"], done)
        self.assertEqual(set(self.files()), {
            f"Movies/{FILM_NEW}/matrix.mkv", f"Movies/{FILM_NEW}/matrix.srt"})
        self.assert_records_match_disk()
        self.assertEqual(self.preview()["rows"], [])
        self.assertEqual(self.undo(done["batch"])["errors"], [])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.one()["status"], "ready")  # and it can be done again
        self.assertTrue(self.apply([self.one()])["results"][0]["ok"])

    def test_a_locked_file_puts_everything_back(self):
        self.west()
        before, records, row, real = self.tree(), self.paths(), self.one(), os.rename

        def locked(source, target):
            if source.endswith("West.Wing.S02E01.mkv"):
                raise PermissionError(13, "in use")
            real(source, target)

        with mock.patch("media.rename.os.rename", locked):
            done = self.apply([row])
        self.assertFalse(done["results"][0]["ok"])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.paths(), records)

    def test_interrupted_at_every_step_can_be_undone(self):
        self.west()
        before, records = self.tree(), self.paths()
        count = 0
        while True:
            row, calls = self.one(), []
            real = {n: getattr(os, n) for n in ("rename", "mkdir", "rmdir")}

            def guard(name):
                def call(*args, **kwargs):
                    # "in", not "startswith": Windows gets a long-path prefix.
                    if str(self.root) in str(args[0]):
                        if len(calls) == count:
                            raise KeyboardInterrupt
                        calls.append(name)
                    return real[name](*args, **kwargs)
                return call

            try:
                with mock.patch("media.rename.os.rename", guard("rename")), \
                        mock.patch("media.rename.os.mkdir", guard("mkdir")), \
                        mock.patch("media.rename.os.rmdir", guard("rmdir")):
                    rename.apply(self.drive, [(row["folder"], row["token"])])
                finished = True
            except KeyboardInterrupt:
                finished = False
            batch = str(FileOperation.objects.last().batch_id)
            self.assertEqual(self.undo(batch)["errors"], [], count)
            self.assertEqual(self.tree(), before, count)
            self.assertEqual(self.paths(), records, count)
            if finished:
                break
            count += 1
        self.assertGreater(count, 10)

    def test_undo_keeps_a_new_folder_that_got_files(self):
        self.linked(test_m8.title(), "Movies/matrix.mkv", extra=["Movies/matrix.mkv"])
        done = self.apply([self.one()])
        self.write(f"Movies/{FILM_NEW}/poster.jpg")
        result = self.undo(done["batch"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(set(self.files()), {
            "Movies/matrix.mkv", f"Movies/{FILM_NEW}/poster.jpg"})
        self.assert_records_match_disk()

    def test_a_later_rename_is_undone_before_the_merge(self):
        self.film()
        before = self.tree()
        first = self.apply([self.one()])
        MediaItem.objects.filter(imdb_id="tt0133093").update(imdb_rating=9.0)
        second = self.apply(
            [self.preview(update="1")["rows"][0]], update=True)
        self.assertTrue(second["results"][0]["ok"], second)
        self.assertIn("newer batch", self.undo(first["batch"])["errors"][0])
        self.undo(second["batch"])
        self.assertEqual(self.undo(first["batch"])["errors"], [])
        self.assertEqual(self.tree(), before)

    def test_blocked_merges(self):
        self.film()
        self.write("Movies/Matrix 4K/new.mkv")
        self.assertIn("changed since", self.one()["reason"])
        (self.root / "Movies/Matrix 4K/new.mkv").unlink()
        (self.root / "Movies" / FILM_NEW).mkdir()
        self.assertIn("already exists", self.one()["reason"])
        (self.root / "Movies" / FILM_NEW).rmdir()
        with mock.patch("media.rename.MAX_PATH", 20):
            self.assertIn("too long", self.one()["reason"])

    def test_the_preview_must_still_be_true(self):
        self.film()
        row = self.one()
        self.write("Movies/Matrix 4K/late.nfo")
        done = self.apply([row])
        self.assertEqual(done["results"][0]["error"], "Changed since the preview.")

    def test_an_undo_cut_short_can_be_run_again(self):
        self.west()
        before, records = self.tree(), self.paths()
        count = 0
        while True:
            done = self.apply([self.one()])
            real, calls = rename._follow, []

            def crash(op, root, undo=False):
                if len(calls) == count:
                    raise KeyboardInterrupt  # the disk changed, the records not
                calls.append(op)
                real(op, root, undo=undo)

            try:
                with mock.patch("media.rename._follow", crash):
                    rename.undo(done["batch"])
                finished = True
            except KeyboardInterrupt:
                finished = False
                self.assertEqual(self.undo(done["batch"])["errors"], [], count)
            self.assertEqual(self.tree(), before, count)
            self.assertEqual(self.paths(), records, count)
            if finished:
                break
            count += 1
        self.assertGreater(count, 10)

    def test_a_loose_video_keeps_its_subtitle_when_renamed(self):
        main = "Movies/The Matrix (1999) - tt0133093"
        self.linked(test_m8.title(), main, "Movies/matrix.mkv", extra=[
            f"{main}/matrix.mkv", "Movies/matrix.mkv", "Movies/matrix.en.srt",
            "Movies/matrix in the air.srt"])
        done = self.apply([self.one()])
        self.assertTrue(done["results"][0]["ok"], done)
        files = self.files()
        self.assertEqual(files[f"Movies/{FILM_NEW}/matrix (2).en.srt"],
                         "Movies/matrix.en.srt")
        self.assertIn("Movies/matrix in the air.srt", files)

    def test_a_trailer_stays_a_trailer(self):
        main, other = "Movies/A tt0133093", "Movies/B"
        self.linked(test_m8.title(), main, other, extra=[
            f"{main}/m.mkv", f"{main}/m-trailer.mkv",
            f"{other}/n.mkv", f"{other}/m-trailer.mkv"])
        self.apply([self.one()])
        self.assertIn(f"Movies/{FILM_NEW}/m (2)-trailer.mkv", self.files())
        scan = self.client.post(f"/api/hard-drives/{self.drive.id}/scan/").data
        self.assertEqual(scan["summary"]["new"], 0)

    def test_folders_for_single_episodes_go_into_their_season(self):
        item = test_m8.title(media_type="series", title_en="West", end_year=2001)
        self.linked(item, "Series/West S02", "Series/West more", extra=[
            "Series/West S02/W.S02E01-GRP/W.S02E01.mkv",
            "Series/West S02/W.S02E02-GRP/W.S02E02.mkv",
            "Series/West more/specials cut/x.mkv", "Series/West more/W.S03E01.mkv"])
        row = self.one()
        self.assertIn("specials cut/x.mkv", " ".join(row["warnings"]))
        self.assertIn("S02/W.S02E01-GRP/W.S02E01.mkv", [f["to"] for f in row["files"]])

    def test_a_linked_title_folder_is_not_merged(self):
        self.film()
        with mock.patch("media.rename._is_link", lambda p: p.endswith("Matrix 4K")):
            self.assertIn("link", self.one()["reason"])
