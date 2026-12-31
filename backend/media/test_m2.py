"""M2: file rows survive edits, scanned files survive title deletion, writers,
ordered IMDb lists, person fields, bulk import counts, upgrade of old data."""
import json
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .imdb import adapter, imdb_scraper
from .ingest import ingest_selections
from .models import (
    Episode,
    HardDrive,
    MediaFile,
    MediaFolder,
    MediaItem,
    Person,
    Season,
)
from .testing_imdb import FakeImdbMixin


class ApiTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))


class FileRowTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.drive = HardDrive.objects.create(label="HDD1")
        self.item = MediaItem.objects.create(imdb_id="tt0000001", title_en="One")
        self.folder = MediaFolder.objects.create(
            drive=self.drive, relative_path="Movies/One", kind="movie",
            imdb_id="tt0000001", state="linked", media_item=self.item)
        self.scanned = MediaFile.objects.create(
            media_item=self.item, hard_drive=self.drive, folder=self.folder,
            file_path="E:/Movies/One/one.mkv", relative_path="Movies/One/one.mkv",
            file_size_bytes=10, season_number=1, episode_number=2)
        self.manual = MediaFile.objects.create(
            media_item=self.item, file_path="/typed/by/hand.mkv")
        self.url = f"/api/media-items/{self.item.id}/"

    def payload(self, row, **changes):
        data = {"id": row.id, "file_path": row.file_path,
                "hard_drive_id": row.hard_drive_id}
        data.update(changes)
        return data

    def patch(self, files):
        response = self.client.patch(
            self.url, {"title_en": "New name", "file_payloads": files}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_edit_keeps_rows_and_scanner_fields(self):
        self.patch([self.payload(self.scanned, quality="1080p"),
                    self.payload(self.manual)])
        row = MediaFile.objects.get(pk=self.scanned.pk)
        self.assertEqual(
            (row.folder, row.relative_path, row.season_number, row.file_size_bytes,
             row.quality, row.created_at),
            (self.folder, "Movies/One/one.mkv", 1, 10, "1080p", self.scanned.created_at))
        self.assertEqual(MediaFile.objects.count(), 2)

    def test_rows_without_id_match_by_drive_and_path(self):
        data = self.payload(self.scanned)
        del data["id"]
        self.patch([data])
        self.assertEqual(list(MediaFile.objects.values_list("pk", flat=True)),
                         [self.scanned.pk])

    def test_removed_and_added_rows(self):
        self.patch([self.payload(self.scanned), {"file_path": "/new.mkv"}])
        self.assertFalse(MediaFile.objects.filter(pk=self.manual.pk).exists())
        self.assertTrue(MediaFile.objects.filter(file_path="/new.mkv").exists())

    def test_path_changed_by_hand_drops_the_scan_link(self):
        self.patch([self.payload(self.scanned, file_path="/elsewhere.mkv")])
        row = MediaFile.objects.get(pk=self.scanned.pk)
        self.assertEqual((row.folder, row.relative_path), (None, ""))

    def test_cannot_take_another_titles_row(self):
        other = MediaItem.objects.create(imdb_id="tt0000002", title_en="Two")
        theirs = MediaFile.objects.create(media_item=other, file_path="/theirs.mkv")
        self.patch([{"id": theirs.id, "file_path": "/mine.mkv"}])
        theirs.refresh_from_db()
        self.assertEqual((theirs.media_item, theirs.file_path), (other, "/theirs.mkv"))

    def check_unlinked(self):
        row = MediaFile.objects.get(pk=self.scanned.pk)
        self.assertIsNone(row.media_item)
        self.assertFalse(MediaFile.objects.filter(pk=self.manual.pk).exists())
        self.folder.refresh_from_db()
        self.assertEqual((self.folder.media_item, self.folder.state), (None, "matched"))

    def test_deleting_a_title_keeps_scanned_files(self):
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        self.check_unlinked()

    def test_bulk_delete_keeps_scanned_files(self):
        self.client.post("/api/media-items/bulk-delete/", {"ids": [self.item.id]},
                         format="json")
        self.check_unlinked()

    def test_deleting_a_drive(self):
        unlinked = MediaFile.objects.create(
            hard_drive=self.drive, folder=self.folder, file_path="x",
            relative_path="Movies/One/x.mkv")
        self.drive.delete()
        self.assertFalse(MediaFile.objects.filter(pk=unlinked.pk).exists())
        self.assertFalse(MediaFolder.objects.exists())
        self.assertEqual(MediaFile.objects.filter(media_item=self.item,
                                                  hard_drive=None).count(), 2)

    def test_one_row_per_drive_and_relative_path(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            MediaFile.objects.create(
                hard_drive=self.drive, file_path="y", relative_path="Movies/One/one.mkv")

    def test_planning_a_move_keeps_the_record_where_it_is(self):
        other = HardDrive.objects.create(label="HDD2")
        self.client.post("/api/media-items/plan-move/",
                         {"ids": [self.item.id], "hard_drive_id": other.id}, format="json")
        row = MediaFile.objects.get(pk=self.scanned.pk)
        self.assertEqual((row.hard_drive, row.folder, row.move_to),
                         (self.drive, self.folder, other))


class PersonTests(ApiTestCase):
    def test_dates_and_nationality_are_saved(self):
        response = self.client.post("/api/persons/", {
            "imdb_person_id": "nm0000001", "first_name": "A", "bio": "text",
            "birth_date": "1970-07-30", "death_date": None, "nationality": "British",
        }, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        person = Person.objects.get()
        self.assertEqual(
            (str(person.birth_date), person.death_date, person.nationality, person.bio),
            ("1970-07-30", None, "British", "text"))


class BulkImportTests(ApiTestCase):
    def send(self, rows, mode):
        rows = [{**r, "skip_duplicates": mode != "create"} for r in rows]
        response = self.client.post(
            "/api/bulk-import/", {"rows": rows, "mode": mode}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def counts(self, result):
        return tuple(result[k] for k in ("created", "updated", "skipped", "total"))

    def test_counts_for_each_mode(self):
        rows = [{"title_english": "Dune", "release_year": 2021},
                {"imdb_id": "tt0000009"}]
        self.assertEqual(self.counts(self.send(rows, "skip")), (2, 0, 0, 2))
        self.assertEqual(self.counts(self.send(rows, "skip")), (0, 0, 2, 2))
        rows[0]["title_original"] = "Dune: Part One"
        self.assertEqual(self.counts(self.send(rows, "update")), (0, 2, 0, 2))
        self.assertEqual(MediaItem.objects.get(title_en="Dune").title_original,
                         "Dune: Part One")
        result = self.send(rows, "create")
        self.assertEqual(self.counts(result), (1, 0, 0, 2))
        self.assertEqual(result["errors"][0]["row"], 1)  # same IMDb id
        self.assertEqual(MediaItem.objects.filter(title_en="Dune").count(), 2)


class IngestTests(FakeImdbMixin, TestCase):
    def test_writers_ordered_lists_and_fetch_time(self):
        before = timezone.now()
        result = ingest_selections([{"imdb_id": "tt0133093"}])[0]
        self.assertEqual(result["status"], "ok", result)
        item = MediaItem.objects.get()
        self.assertGreaterEqual(item.details_fetched_at, before)
        self.assertTrue(item.imdb_genres["genres"])
        self.assertIn("Cyberpunk", item.imdb_genres["interests"])
        self.assertTrue(item.credits.filter(role="writer").exists(),
                        list(item.credits.values_list("role", flat=True)))


class UpgradeTests(TransactionTestCase):
    """0007 on a database that already holds data."""

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        super().tearDown()

    def test_old_rows_survive_and_the_step_can_be_undone(self):
        old = self.migrate([("media", "0006_genre_description")])
        model = lambda name: old.get_model("media", name)
        drive = model("HardDrive").objects.create(label="HDD1")
        model("HardDrive").objects.create(label="HDD2")
        item = model("MediaItem").objects.create(imdb_id="tt0000001", title_en="Old")
        season = model("Season").objects.create(media_item=item, season_number=1)
        episode = model("Episode").objects.create(season=season, episode_number=1)
        for _ in range(2):  # duplicates are possible in old data
            model("MediaFile").objects.create(
                media_item=item, hard_drive=drive, file_path="/a.mkv", episode=episode)
        model("Person").objects.create(imdb_person_id="nm1", first_name="P")

        self.migrate([("media", "0007_media_folders_and_file_tracking")])
        self.assertEqual(MediaFile.objects.filter(
            media_item_id=item.pk, episode_id=episode.pk, relative_path="",
            folder=None).count(), 2)
        self.assertEqual(HardDrive.objects.count(), 2)
        self.assertEqual(Person.objects.get().nationality, "")
        self.assertEqual(MediaItem.objects.get().imdb_genres, {})
        self.assertEqual((Season.objects.count(), Episode.objects.count()), (1, 1))

        old = self.migrate([("media", "0006_genre_description")])
        self.assertEqual(old.get_model("media", "MediaFile").objects.count(), 2)


class RealPageWriterTests(SimpleTestCase):
    def test_writers_are_read_from_a_saved_imdb_page(self):
        data_map = json.loads(Path(imdb_scraper.DEFAULT_MAP).read_text(encoding="utf-8"))
        page = json.loads((Path(__file__).parent / "fixtures_imdb/real/matrix_title.json")
                          .read_text(encoding="utf-8"))
        with mock.patch.object(imdb_scraper.Client, "next_data", return_value=page):
            raw = imdb_scraper.scrape_page(
                imdb_scraper.Client(None, "test"), data_map, "title", "tt0133093", [])
        names = [p["name"] for p in adapter._credits(raw, "writer")]
        self.assertIn("Lana Wachowski", names)
        interests = adapter._interest_names(raw, data_map.get("franchise_interests") or ())
        self.assertIn("Action Epic", interests)
