"""Missing files: renames, news only once, forget, confirmed replacements."""
import shutil

from django.test import TestCase

from . import test_m4
from .models import Episode, MediaFile, MediaFolder, MediaItem, Season
from .test_m4 import FILM, SHOW

E1, E2 = f"{SHOW}/S01/Show.S01E01.mkv", f"{SHOW}/S01/Show.S01E02.mp4"


class MissingFileTests(TestCase):
    write, plug, call = test_m4.ScanTests.write, test_m4.ScanTests.plug, test_m4.ScanTests.call

    def setUp(self):
        test_m4.ScanTests.setUp(self)
        self.item = MediaItem.objects.create(
            imdb_id="tt0000001", title_en="Show", media_type="series")
        Season.objects.create(media_item=self.item, season_number=1)
        self.call("add", paths=[SHOW, FILM])
        MediaFile.objects.filter(relative_path__startswith=SHOW).update(media_item=self.item)
        MediaFolder.objects.filter(relative_path=SHOW).update(
            media_item=self.item, state="linked")
        self.call("add", paths=[SHOW])
        from .episodes import link_series
        link_series(self.item)

    def record(self, path):
        return MediaFile.objects.get(relative_path=path)

    def rename(self, old, new):
        (self.root / new).parent.mkdir(parents=True, exist_ok=True)
        (self.root / old).rename(self.root / new)

    def test_a_rename_in_the_folder_is_followed(self):
        before = self.record(E1)
        MediaFile.objects.filter(pk=before.pk).update(subtitle_ticks={"fa": True})
        new = f"{SHOW}/S01/Show.first.mkv"
        self.rename(E1, new)
        result = self.call("scan")
        self.assertEqual(result["renamed"], [{"from": E1, "to": new}])
        self.assertEqual(result["summary"]["missing"], 0)
        after = self.record(new)
        self.assertEqual((after.pk, after.episode_id, after.episode_number, after.subtitle_ticks),
                         (before.pk, before.episode_id, 1, {"fa": True}))
        self.assertIsNotNone(after.episode_id)

    def test_two_possible_files_are_not_paired(self):
        self.rename(E1, f"{SHOW}/S01/a.mkv")
        self.write(f"{SHOW}/S01/b.mkv", 201)
        result = self.call("scan")
        self.assertEqual((result["renamed"], result["summary"]["missing"]), ([], 1))

    def test_moved_and_renamed_is_linked_by_adding(self):
        pk = self.record(E1).pk
        self.rename(E1, "Series/Other (2021)/Other.S01E01.mkv")
        result = self.call("scan")
        other = next(i for i in result["items"] if i["name"] == "Other (2021)")
        self.assertEqual(other["files"][0]["status"], "known")
        self.call("add", paths=["Series/Other (2021)"])
        self.assertEqual(self.record("Series/Other (2021)/Other.S01E01.mkv").pk, pk)

    def test_only_new_losses_are_news(self):
        (self.root / E1).unlink()
        first = self.call("scan")
        self.assertEqual(first["newly_missing"], 1)
        second = self.call("scan")
        self.assertEqual((second["summary"]["missing"], second["newly_missing"]),
                         (1, 0))
        # Adding after a scan keeps what that scan called new.
        kept = self.call("add", paths=[SHOW], since=first["since"])
        self.assertEqual(kept["newly_missing"], 1)

    def test_forget_removes_records_and_an_emptied_folder(self):
        record = self.record(E1)
        keep = self.record(E2)
        (self.root / E1).unlink()
        self.call("scan")
        self.assertEqual(self.call("forget", files=[record.pk, keep.pk]), {"forgotten": 1})
        self.assertFalse(MediaFile.objects.filter(pk=record.pk).exists())
        self.assertFalse(Episode.objects.filter(season__media_item=self.item,
                                                episode_number=1).exists())
        self.assertTrue(MediaFolder.objects.filter(relative_path=SHOW).exists())
        shutil.rmtree(self.root / SHOW)
        self.call("scan")
        self.assertEqual(self.call("forget", all=True), {"forgotten": 1})
        self.assertFalse(MediaFolder.objects.filter(relative_path=SHOW).exists())
        self.assertTrue(MediaItem.objects.filter(pk=self.item.pk).exists())
        self.call("forget", expected=400, files=[])

    def test_another_release_of_an_episode_waits_for_the_user(self):
        before = self.record(E1)
        (self.root / E1).unlink()
        new = f"{SHOW}/S01/Show.S01E01.720p.mkv"
        self.write(new, 999)
        result = self.call("scan")
        pair = result["replacements"][0]
        self.assertEqual((pair["id"], pair["old"], pair["new"]), (before.pk, E1, new))
        self.assertEqual(result["renamed"], [])
        done = self.call("replace", file=pair["id"], path=pair["new"],
                         since=result["since"])
        self.assertEqual((done["replacements"], done["summary"]["missing"]), ([], 0))
        after = self.record(new)
        self.assertEqual((after.pk, after.episode_id, after.quality, after.file_size_bytes),
                         (before.pk, before.episode_id, "720p", 999))
        self.call("replace", expected=400, file=pair["id"], path=pair["new"])
