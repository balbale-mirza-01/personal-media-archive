"""M8: standard folder names, applied on a temporary drive and undone."""
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from . import naming, rename
from .models import FileOperation, HardDrive, MediaFile, MediaFolder, MediaItem

FILM = "Movies/The Matrix (1999) - tt0133093"
FILM_NEW = "The Matrix (1999) [R,8.7,Cyberpunk,Action,Sci-Fi] tt0133093"
SHOW = "Series/Show"
SHOW_NEW = "Show (2008-2013) [TVMA,9.5,Drug Crime,Crime,Drama] tt0903747"
RELEASE = "Series/The.West.Wing.S01.720p.BluRay-GRP"
WING_NEW = "The West Wing (1999-2006) [TV14,8.9,Political Drama,Drama] tt0200276"


def title(**fields):
    defaults = {
        "media_type": "movie", "title_en": "The Matrix", "year": 1999,
        "mpa_rating": "R", "imdb_rating": 8.7, "imdb_id": "tt0133093",
        "imdb_genres": {"genres": ["Action", "Sci-Fi"],
                        "interests": ["Cyberpunk", "Action", "Sci-Fi"]},
    }
    return MediaItem(**{**defaults, **fields})


class NamingTests(SimpleTestCase):
    def test_build(self):
        item = title()
        names, _ = naming.genre_names(item)
        self.assertEqual(naming.build(item, names), FILM_NEW)

    def test_missing_values_keep_their_slots_and_bad_characters_go(self):
        item = title(title_en='Mission: Impossible? A/B "x".', mpa_rating="Not Rated",
                     imdb_rating=None, imdb_genres={"genres": ["Drama"]})
        self.assertEqual(naming.build(item, ["Drama"]),
                         "Mission - Impossible A-B x (1999) [,,Drama] tt0133093")
        item.mpa_rating, item.imdb_rating = "PG-13", 7
        self.assertIn("[PG13,7.0]", naming.build(item, []))

    def test_years(self):
        cases = {(2022, None): "(2022-)", (2019, 2019): "(2019)",
                 (2011, 2019): "(2011-2019)"}
        for (start, end), expected in cases.items():
            self.assertEqual(naming.years(title(
                media_type="series", year=start, end_year=end)), expected)

    def test_standard(self):
        good = ["The Rose (1979) [R,7,Drama,Romance] tt0079826",
                "A (2013) [PG13,7.5,Dystopian Sci-Fi] tt0079826",
                "A (2013) [,7.5,Drama] tt0079826", "A (2013) [R,,Drama] tt0079826"]
        for name in good:
            self.assertTrue(naming.is_standard(name, "movie", "tt0079826"), name)
        for name in ["The Rose (1979) - tt0079826", "The Rose (1979) [R,7] tt0000001",
                     "A (2011-2019) [R,7] tt0079826", "A tt0079826"]:
            self.assertFalse(naming.is_standard(name, "movie", "tt0079826"), name)
        self.assertTrue(naming.is_standard(
            "A (2022-) [R,7] tt0079826", "series", "tt0079826"))

    def test_interests_are_dropped_from_the_end(self):
        item = title(imdb_genres={"genres": ["Action"],
                                  "interests": ["Cyberpunk", "Action", "Dystopia"]})
        full = naming.build(item, ["Cyberpunk", "Action", "Dystopia"])
        name, dropped = naming.fitting(item, lambda n: len(n) < len(full))
        self.assertEqual((dropped, name), (["Dystopia"], naming.build(
            item, ["Cyberpunk", "Action"])))
        self.assertEqual(naming.fitting(item, lambda n: False)[0], None)


class RenameTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "disk"
        self.write(f"{FILM}/matrix.mkv")
        self.write(f"{FILM}/matrix.srt")
        self.write(f"{SHOW}/Season 1/Show.S01E01.mkv")
        self.write(f"{SHOW}/Season 2/Show.S02E01.mkv")
        self.write(f"{SHOW}/Subs/a.srt")
        self.write(f"{RELEASE}/West.Wing.S01E01.mkv")
        listing = self.tmp / "volumes.json"
        listing.write_text(json.dumps(
            [{"root": str(self.root), "serial": "AAAA0001", "label": "HDD1"}]))
        env = mock.patch.dict(os.environ, {"MEDIA_FAKE_VOLUMES": str(listing)})
        env.start()
        self.addCleanup(env.stop)
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")
        self.client.post(f"/api/hard-drives/{self.drive.id}/add/",
                         {"paths": [FILM, SHOW, RELEASE]}, format="json")
        self.film = self.link(FILM, title())
        self.show = self.link(SHOW, title(
            media_type="series", title_en="Show", year=2008, end_year=2013,
            mpa_rating="TV-MA", imdb_rating=9.5, imdb_id="tt0903747",
            imdb_genres={"genres": ["Crime", "Drama"],
                         "interests": ["Drug Crime", "Crime", "Drama"]}))
        self.wing = self.link(RELEASE, title(
            media_type="series", title_en="The West Wing", year=1999, end_year=2006,
            mpa_rating="TV-14", imdb_rating=8.9, imdb_id="tt0200276",
            imdb_genres={"genres": ["Drama"], "interests": ["Political Drama"]}))
        self.before = self.tree()
        self.records = self.paths()

    def write(self, path):
        full = self.root / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(path)

    def link(self, path, item):
        item.save()
        folder = MediaFolder.objects.get(relative_path=path)
        folder.media_item, folder.state = item, "linked"
        folder.save()
        folder.files.update(media_item=item)
        return folder

    def tree(self):
        return sorted(p.relative_to(self.root).as_posix() + ("/" if p.is_dir() else "")
                      for p in self.root.rglob("*"))

    def paths(self):
        return sorted((f.relative_path, f.file_path) for f in MediaFile.objects.all())

    def preview(self, **params):
        response = self.client.get("/api/rename/", {"drive": self.drive.id, **params})
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def rows(self, **params):
        return {r["path"]: r for r in self.preview(**params)["rows"]}

    def apply(self, rows, update=False):
        response = self.client.post("/api/rename/apply/", {
            "drive": self.drive.id, "update": update,
            "rows": [{"folder": r["folder"], "token": r["token"]} for r in rows],
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def undo(self, batch):
        response = self.client.post("/api/rename/undo/", {"batch": batch}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def assert_records_match_disk(self):
        for record in MediaFile.objects.all():
            self.assertTrue((self.root / record.relative_path).is_file(),
                            record.relative_path)
            self.assertEqual(Path(record.file_path), self.root / record.relative_path)

    def test_preview_changes_nothing(self):
        rows = self.rows()
        self.assertEqual({p: (r["status"], r["new_name"]) for p, r in rows.items()}, {
            FILM: ("ready", FILM_NEW), SHOW: ("ready", SHOW_NEW),
            RELEASE: ("ready", WING_NEW)})
        self.assertEqual(rows[SHOW]["seasons"], [
            {"from": "Season 1", "to": "S01"}, {"from": "Season 2", "to": "S02"}])
        self.assertEqual(rows[RELEASE]["wrap"], "S01")
        self.assertEqual(self.tree(), self.before)
        self.assertEqual(FileOperation.objects.count(), 0)

    def test_apply_then_undo_restores_the_exact_tree(self):
        done = self.apply(self.rows().values())
        self.assertTrue(all(r["ok"] for r in done["results"]), done)
        after = self.tree()
        for path in [f"Movies/{FILM_NEW}/matrix.srt",
                     f"Series/{SHOW_NEW}/S01/Show.S01E01.mkv",
                     f"Series/{SHOW_NEW}/S02/Show.S02E01.mkv",
                     f"Series/{SHOW_NEW}/Subs/a.srt",
                     f"Series/{WING_NEW}/S01/West.Wing.S01E01.mkv"]:
            self.assertIn(path, after)
        self.assertEqual(len([p for p in after if not p.endswith("/")]), 6)
        self.wing.refresh_from_db()
        self.assertEqual(self.wing.relative_path, f"Series/{WING_NEW}")
        self.assert_records_match_disk()
        self.assertEqual(self.preview()["rows"], [])
        self.assertEqual(self.preview()["standard"], 3)
        # A rescan sees the same files, none new and none missing.
        scan = self.client.post(f"/api/hard-drives/{self.drive.id}/scan/").data
        self.assertEqual((scan["summary"]["new"], scan["summary"]["missing"]), (0, 0))

        self.assertEqual(self.undo(done["batch"])["errors"], [])
        self.assertEqual(self.tree(), self.before)
        self.assertEqual(self.paths(), self.records)
        self.wing.refresh_from_db()
        self.assertEqual(self.wing.relative_path, RELEASE)
        statuses = set(FileOperation.objects.values_list("status", flat=True))
        self.assertEqual(statuses, {"undone"})
        history = self.client.get("/api/rename/history/").data["batches"]
        self.assertEqual(len(history), 1)

    def test_a_locked_folder_is_put_back_and_the_others_go_on(self):
        real = os.rename

        def locked(source, target):
            if source.endswith("Show") and "tt0903747" in target:
                raise PermissionError(13, "in use")
            real(source, target)

        with mock.patch("media.rename.os.rename", locked):
            done = self.apply(self.rows().values())
        ok = {r["folder"]: r["ok"] for r in done["results"]}
        self.assertEqual(ok, {self.film.pk: True, self.show.pk: False,
                              self.wing.pk: True})
        self.assertTrue((self.root / SHOW / "Season 1").is_dir())
        self.assertTrue((self.root / SHOW / "Season 2").is_dir())
        self.assert_records_match_disk()

    def test_failed_season_move_leaves_no_empty_folder(self):
        with mock.patch("media.rename.os.rename", side_effect=PermissionError()):
            done = self.apply([self.rows()[RELEASE]])
        self.assertFalse(done["results"][0]["ok"])
        self.assertEqual(self.tree(), self.before)

    def test_interrupted_batch_is_sorted_out_and_undoable(self):
        real, calls = os.rename, []

        def crash(source, target):
            calls.append(source)
            if len(calls) == 2:
                raise KeyboardInterrupt
            real(source, target)
            if len(calls) == 1:
                return

        row = self.rows()[SHOW]
        with mock.patch("media.rename.os.rename", crash):
            with self.assertRaises(KeyboardInterrupt):
                rename.apply(self.drive, [(row["folder"], row["token"])])
        # The first move happened and was recorded, the second did not.
        rows = self.rows()
        self.assertEqual(
            sorted(FileOperation.objects.values_list("status", flat=True)),
            ["done", "failed", "failed"])
        self.assertEqual(rows[SHOW]["seasons"], [{"from": "Season 2", "to": "S02"}])
        self.undo(str(FileOperation.objects.first().batch_id))
        self.assertEqual(self.tree(), self.before)

    def test_done_on_disk_but_not_recorded(self):
        batch = uuid.uuid4()
        op = FileOperation.objects.create(
            batch_id=batch, kind="rename", drive=self.drive, folder=self.film,
            source=FILM, target=f"Movies/{FILM_NEW}")
        os.rename(self.root / FILM, self.root / "Movies" / FILM_NEW)
        self.preview()
        op.refresh_from_db()
        self.assertEqual(op.status, "done")
        self.assert_records_match_disk()

    def test_crash_between_mkdir_and_move(self):
        batch = uuid.uuid4()
        target = f"Series/{WING_NEW}"
        common = {"batch_id": batch, "drive": self.drive, "folder": self.wing}
        FileOperation.objects.create(kind="mkdir", source=target, **common)
        FileOperation.objects.create(
            kind="move", source=RELEASE, target=f"{target}/S01", **common)
        os.mkdir(self.root / target)
        self.assertEqual(self.rows()[RELEASE]["status"], "ready")
        self.assertEqual(self.tree(), self.before)

    def test_apply_refuses_a_name_that_was_not_shown(self):
        row = self.rows()[FILM]
        MediaItem.objects.filter(imdb_id="tt0133093").update(imdb_rating=1.0)
        done = self.apply([row])
        self.assertEqual(done["results"][0]["error"], "Changed since the preview.")
        self.assertEqual(self.tree(), self.before)

    def test_blocked_rows(self):
        self.write(f"{FILM}/part2.mkv")  # not scanned yet
        (self.root / "Series" / SHOW_NEW).mkdir()
        MediaItem.objects.filter(imdb_id="tt0200276").update(imdb_genres={})
        rows = self.rows()
        self.assertIn("Changed since the last scan", rows[FILM]["reason"])
        self.assertIn("already exists", rows[SHOW]["reason"])
        self.assertIn("Refresh", rows[RELEASE]["reason"])
        done = self.apply(rows.values())
        self.assertFalse(any(r["ok"] for r in done["results"]))

    def test_two_folders_of_a_title_wait_for_merge(self):
        self.write("Movies/Matrix copy/m.mkv")
        self.client.post(f"/api/hard-drives/{self.drive.id}/add/",
                         {"paths": ["Movies/Matrix copy"]}, format="json")
        self.link("Movies/Matrix copy", MediaItem.objects.get(imdb_id="tt0133093"))
        self.assertIn("Needs merge", self.rows()[FILM]["reason"])

    def test_path_limit_counts_the_files_inside(self):
        row = self.rows()[FILM]
        longest = len(os.path.join(str(self.root), "Movies", FILM_NEW, "matrix.mkv"))
        with mock.patch("media.rename.MAX_PATH", longest - 1):
            row = self.rows()[FILM]
        self.assertEqual((row["status"], row["dropped"]), ("ready", ["Cyberpunk"]))
        with mock.patch("media.rename.MAX_PATH", 20):
            self.assertIn("too long", self.rows()[FILM]["reason"])

    def test_update_is_a_separate_choice(self):
        self.apply([self.rows()[FILM]])
        MediaItem.objects.filter(imdb_id="tt0133093").update(imdb_rating=9.0)
        self.assertNotIn(f"Movies/{FILM_NEW}", self.rows())
        row = self.rows(update="1")[f"Movies/{FILM_NEW}"]
        self.assertIn(",9.0,", row["new_name"])
        self.assertTrue(self.apply([row], update=True)["results"][0]["ok"])

    def test_undo_reports_a_folder_that_moved_since(self):
        done = self.apply([self.rows()[FILM]])
        os.rename(self.root / "Movies" / FILM_NEW, self.root / "Movies" / "Elsewhere")
        result = self.undo(done["batch"])
        self.assertEqual((result["undone"], len(result["errors"])), (0, 1))

    def add(self, path):
        self.client.post(f"/api/hard-drives/{self.drive.id}/add/",
                         {"paths": [path]}, format="json")

    def scan(self):
        self.client.post(f"/api/hard-drives/{self.drive.id}/scan/")

    def test_a_missing_record_on_a_new_path_blocks_the_row(self):
        MediaFile.objects.create(
            hard_drive=self.drive, folder=self.show, file_name="Show.S01E01.mkv",
            file_path="x", relative_path=f"{SHOW}/S01/Show.S01E01.mkv",
            missing_since=timezone.now())
        self.assertIn("already use", self.rows()[SHOW]["reason"])

    def test_database_failure_puts_the_disk_back(self):
        row = self.rows()[FILM]
        with mock.patch("media.rename._follow", side_effect=RuntimeError("locked")):
            done = self.apply([row])
        self.assertIn("database", done["results"][0]["error"])
        self.assertEqual(self.tree(), self.before)

    def test_undo_refuses_when_records_hold_the_old_path(self):
        done = self.apply([self.rows()[FILM]])
        MediaFile.objects.create(
            hard_drive=self.drive, file_name="matrix.mkv", file_path="x",
            relative_path=f"{FILM}/matrix.mkv")
        result = self.undo(done["batch"])
        self.assertIn("already use", result["errors"][0])
        self.assertTrue((self.root / "Movies" / FILM_NEW / "matrix.mkv").is_file())

    def test_leading_dots_are_dropped(self):
        self.assertTrue(naming.build(title(title_en="...And Justice"), []).startswith(
            "And Justice (1999)"))

    def test_season_only_change_in_a_standard_name(self):
        self.apply([self.rows()[SHOW]])
        folder = self.root / "Series" / SHOW_NEW
        os.rename(folder / "S02", folder / "Season 2")
        self.scan()
        MediaFile.objects.filter(relative_path__contains="/S02/").delete()
        self.add(f"Series/{SHOW_NEW}")
        MediaItem.objects.filter(imdb_id="tt0903747").update(imdb_rating=1.0)
        row = self.rows()[f"Series/{SHOW_NEW}"]
        self.assertEqual(row["new_name"], SHOW_NEW)
        self.assertTrue(self.apply([row])["results"][0]["ok"])

    def test_an_s01_without_videos_is_not_overwritten(self):
        self.write(f"{SHOW}/S01/only.srt")
        row = self.rows()[SHOW]
        self.assertEqual(row["seasons"], [{"from": "Season 2", "to": "S02"}])

    def test_undo_keeps_a_wrap_that_has_grown(self):
        done = self.apply([self.rows()[RELEASE]])
        self.write(f"Series/{WING_NEW}/S02/e.mkv")
        result = self.undo(done["batch"])
        self.assertIn("other things", result["errors"][0])
        self.wing.refresh_from_db()
        self.assertEqual(self.wing.relative_path, f"Series/{WING_NEW}")
        self.assert_records_match_disk()

    def test_newer_batch_is_undone_first(self):
        first = self.apply([self.rows()[FILM]])
        MediaItem.objects.filter(imdb_id="tt0133093").update(imdb_rating=9.0)
        second = self.apply(
            [self.rows(update="1")[f"Movies/{FILM_NEW}"]], update=True)
        self.assertIn("newer batch", self.undo(first["batch"])["errors"][0])
        self.undo(second["batch"])
        self.undo(first["batch"])
        self.assertEqual(self.tree(), self.before)

    def test_leftover_new_folder_is_removed_later(self):
        FileOperation.objects.create(
            batch_id=uuid.uuid4(), kind="mkdir", status="done", drive=self.drive,
            folder=self.wing, source=f"Series/{WING_NEW}")
        os.mkdir(self.root / "Series" / WING_NEW)
        self.assertEqual(self.rows()[RELEASE]["status"], "ready")

    def test_unplugged_drive_keeps_operations_planned_and_undo_says_so(self):
        op = FileOperation.objects.create(
            batch_id=uuid.uuid4(), kind="rename", drive=self.drive, folder=self.film,
            source=FILM, target="Movies/x")
        rename.recover(self.drive, str(self.tmp / "gone"))
        op.refresh_from_db()
        self.assertEqual(op.status, "planned")
        (self.tmp / "volumes.json").write_text("[]")
        response = self.client.post(
            "/api/rename/undo/", {"batch": str(op.batch_id)}, format="json")
        self.assertIn("not connected", response.data["error"])

    def test_only_this_computer(self):
        response = self.client.get("/api/rename/", {"drive": self.drive.id},
                                   HTTP_X_FORWARDED_FOR="192.168.1.20")
        self.assertEqual(response.status_code, 403)


class FlatSeriesTests(TestCase):
    """Episode files lying directly in a series folder (plan A3)."""

    FLAT = "Series/With Love"
    NEW = "With Love (2021-2023) [TV14,7.0,Drama] tt1111111"
    VIDEO = "With.Love.S02E04.720p-GRP.mkv"
    SUBS = ["With_Love_-_S01E01_(2021).eng.srt", "With_Love_-_S01E02_(2021).eng.srt",
            "With_Love_-_S02E04_(2021).eng.srt"]

    write = RenameTests.write
    link = RenameTests.link
    tree = RenameTests.tree
    paths = RenameTests.paths
    preview = RenameTests.preview
    rows = RenameTests.rows
    apply = RenameTests.apply
    undo = RenameTests.undo
    add = RenameTests.add
    assert_records_match_disk = RenameTests.assert_records_match_disk

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "disk"
        for name in [self.VIDEO, "With.Love.S02E04.720p-GRP.nfo", "Info.NFO", *self.SUBS]:
            self.write(f"{self.FLAT}/{name}")
        listing = self.tmp / "volumes.json"
        listing.write_text(json.dumps(
            [{"root": str(self.root), "serial": "AAAA0001", "label": "HDD1"}]))
        env = mock.patch.dict(os.environ, {"MEDIA_FAKE_VOLUMES": str(listing)})
        env.start()
        self.addCleanup(env.stop)
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")
        self.add(self.FLAT)
        self.show = self.link(self.FLAT, title(
            media_type="series", title_en="With Love", year=2021, end_year=2023,
            mpa_rating="TV-14", imdb_rating=7.0, imdb_id="tt1111111",
            imdb_genres={"genres": ["Drama"]}))
        self.before = self.tree()
        self.records = self.paths()

    def only(self, **params):
        (row,) = self.preview(**params)["rows"]
        return row

    def test_files_go_into_their_seasons_and_undo_restores(self):
        row = self.only()
        self.assertEqual(row["create"], ["S01", "S02"])
        self.assertEqual(self.tree(), self.before)
        done = self.apply([row])
        self.assertTrue(done["results"][0]["ok"], done)
        base = f"Series/{self.NEW}"
        self.assertEqual(self.tree(), sorted([
            "Series/", f"{base}/", f"{base}/Info.NFO", f"{base}/S01/", f"{base}/S02/",
            f"{base}/S01/{self.SUBS[0]}", f"{base}/S01/{self.SUBS[1]}",
            f"{base}/S02/{self.SUBS[2]}", f"{base}/S02/{self.VIDEO}",
            f"{base}/S02/With.Love.S02E04.720p-GRP.nfo"]))
        self.assert_records_match_disk()
        self.assertEqual(self.preview()["rows"], [])
        scan = self.client.post(f"/api/hard-drives/{self.drive.id}/scan/").data
        self.assertEqual((scan["summary"]["new"], scan["summary"]["missing"]), (0, 0))

        self.assertEqual(self.undo(done["batch"])["errors"], [])
        self.assertEqual(self.tree(), self.before)
        self.assertEqual(self.paths(), self.records)
        self.show.refresh_from_db()
        self.assertEqual(self.show.relative_path, self.FLAT)

    def test_a_folder_already_standard_still_gets_its_seasons(self):
        base = f"Series/{self.NEW}"
        os.rename(self.root / self.FLAT, self.root / base)
        self.show.relative_path = base
        self.show.save()
        for record in MediaFile.objects.all():
            record.relative_path = f"{base}/{record.file_name}"
            record.save()
        row = self.only()
        self.assertEqual((row["status"], row["new_name"], len(row["moves"])),
                         ("ready", self.NEW, 5))
        self.assertTrue(self.apply([row])["results"][0]["ok"])
        self.assert_records_match_disk()

    def test_an_existing_season_folder_is_used_and_nothing_overwritten(self):
        self.write(f"{self.FLAT}/Season 2/With.Love.S02E01.mkv")
        self.write(f"{self.FLAT}/Season 2/{self.SUBS[2]}")
        self.add(self.FLAT)
        row = self.only()
        self.assertEqual(row["create"], ["S01"])
        self.assertIn("already has that name", " ".join(row["warnings"]))
        self.assertTrue(self.apply([row])["results"][0]["ok"])
        base = self.root / "Series" / self.NEW
        self.assertTrue((base / "S02" / self.VIDEO).is_file())
        self.assertEqual((base / self.SUBS[2]).read_text(), f"{self.FLAT}/{self.SUBS[2]}")
        self.assertEqual((base / "S02" / self.SUBS[2]).read_text(),
                         f"{self.FLAT}/Season 2/{self.SUBS[2]}")
        self.assert_records_match_disk()

    def test_files_without_a_season_stay_and_are_listed(self):
        self.write(f"{self.FLAT}/Trailer of the year.mkv")
        self.add(self.FLAT)
        row = self.only()
        self.assertIn("Trailer of the year.mkv", " ".join(row["warnings"]))
        done = self.apply([row])
        left = self.only()
        self.assertEqual((left["status"], left["reason"]),
                         ("blocked", "Move these files by hand."))
        self.undo(done["batch"])
        self.assertIn(f"{self.FLAT}/Trailer of the year.mkv", self.tree())

    def test_a_season_folder_name_with_other_seasons_files(self):
        base = "Series/With.Love.S01.720p"
        for name in ["With.Love.S01E01.mkv", "With.Love.S02E01.mkv"]:
            self.write(f"{base}/{name}")
        self.add(base)
        self.link(base, MediaItem(media_type="series", title_en="Other", year=2020,
                                  imdb_id="tt2222222",
                                  imdb_genres={"genres": ["Drama"]}))
        row = self.rows()[base]
        self.assertEqual((row["wrap"], row["create"]), ("", ["S01", "S02"]))

    def test_a_locked_file_puts_the_whole_title_back(self):
        row, real = self.only(), os.rename

        def locked(source, target):
            if source.endswith(self.VIDEO) and "S02" in target:
                raise PermissionError(13, "in use")
            real(source, target)

        with mock.patch("media.rename.os.rename", locked):
            done = self.apply([row])
        self.assertFalse(done["results"][0]["ok"])
        self.assertEqual(self.tree(), self.before)
        self.assertEqual(self.paths(), self.records)

    def test_undo_leaves_a_season_folder_that_got_new_files(self):
        done = self.apply([self.only()])
        self.write(f"Series/{self.NEW}/S02/new.mkv")
        result = self.undo(done["batch"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn(f"{self.FLAT}/{self.VIDEO}", self.tree())
        self.assertIn(f"{self.FLAT}/S02/new.mkv", self.tree())
        self.assert_records_match_disk()

    def test_interrupted_between_moves(self):
        row, real, calls = self.only(), os.rename, []

        def crash(source, target):
            if len(calls) == 2:
                raise KeyboardInterrupt
            calls.append(source)
            real(source, target)

        with mock.patch("media.rename.os.rename", crash):
            with self.assertRaises(KeyboardInterrupt):
                rename.apply(self.drive, [(row["folder"], row["token"])])
        batch = str(FileOperation.objects.first().batch_id)
        self.assertEqual(len(self.only()["moves"]), 3)
        self.assertEqual(self.undo(batch)["errors"], [])
        self.assertEqual(self.tree(), self.before)

    def moves(self, path=None):
        rows = self.rows()
        return {m["file"]: m["to"] for m in rows[path or self.FLAT]["moves"]}

    def test_the_folder_name_gives_no_season_to_a_file(self):
        base = "Series/Love.S01-S03.Complete"
        for name in ["Love.S02E01.mkv", "Cast reunion.mkv", "eng.srt", "Love Season 3 ep.srt"]:
            self.write(f"{base}/{name}")
        self.add(base)
        self.link(base, MediaItem(media_type="series", title_en="Love", year=2016,
                                  imdb_id="tt3333333",
                                  imdb_genres={"genres": ["Drama"]}))
        self.assertEqual(self.moves(base), {
            "Love.S02E01.mkv": "S02", "Love Season 3 ep.srt": "S03"})

    def test_subtitles_stay_with_a_video_that_stays(self):
        self.write(f"{self.FLAT}/With.Love.S02E05.m4v")
        self.write(f"{self.FLAT}/With.Love.S02E05.srt")
        self.write(f"{self.FLAT}/{self.VIDEO[:-4]}_en.srt")
        self.write(f"{self.FLAT}/S02/{self.VIDEO}")
        self.add(self.FLAT)
        moves = self.moves()
        self.assertNotIn("With.Love.S02E05.srt", moves)
        self.assertNotIn(f"{self.VIDEO[:-4]}_en.srt", moves)

    def test_a_deleted_file_does_not_stop_the_undo(self):
        done = self.apply([self.only()])
        (self.root / "Series" / self.NEW / "S02" / "With.Love.S02E04.720p-GRP.nfo").unlink()
        result = self.undo(done["batch"])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn(f"{self.FLAT}/{self.VIDEO}", self.tree())
        self.assert_records_match_disk()

    def test_a_left_over_season_folder_does_not_block_older_batches(self):
        first = self.apply([self.only()])
        base = f"Series/{self.NEW}"
        self.write(f"{base}/With.Love.S03E01.mkv")
        self.add(base)
        second = self.apply([self.only()])
        self.write(f"{base}/S03/other.txt")
        self.undo(second["batch"])
        self.assertNotIn("newer batch", " ".join(self.undo(first["batch"])["errors"]))
        self.assertIn(f"{self.FLAT}/{self.VIDEO}", self.tree())
