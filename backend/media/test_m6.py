"""M6: fetching details for matched folders. IMDb is faked."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from . import match_queue
from .models import HardDrive, MediaFile, MediaFolder, MediaItem, Tag
from .testing_imdb import FakeImdbMixin

MATRIX, BAD = "tt0133093", "tt0903747"


class FetchTests(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")

    def folder(self, path, imdb_id, drive=None, state="matched"):
        drive = drive or self.drive
        row = MediaFolder.objects.create(
            drive=drive, relative_path=path, imdb_id=imdb_id, state=state,
            kind="series" if path.startswith("Series/") else "movie",
            parsed_title=match_queue.parse_name(path.rsplit("/", 1)[-1])[0])
        MediaFile.objects.create(
            hard_drive=drive, folder=row, file_name="a.mkv",
            relative_path=f"{path}/a.mkv", file_path=f"{path}/a.mkv")
        return row

    def post(self, url, expected=200, **data):
        response = self.client.post(f"/api/match-queue/{url}", data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def run_batch(self, size=20):
        """What the Queue tab does: one title per request."""
        after, results = 0, []
        while len(results) < size:
            result = self.post("fetch-next/", after=after)
            if result["cursor"] == after and not result["blocked"]:
                break
            results.append(result)
            after = result["cursor"]
            if result["blocked"] or not result["remaining"]:
                break
        return results

    def pages(self, imdb_id):
        return [label for i, label in self.requests if i == imdb_id]

    def test_fetch_stores_the_title_and_links(self):
        row = self.folder("Movies/The Matrix (1999)", MATRIX)
        result = self.post("fetch-next/")
        self.assertEqual((result["title"], result["remaining"], result["error"]),
                         ("The Matrix", 0, ""))
        row.refresh_from_db()
        item = MediaItem.objects.get()
        self.assertEqual((row.state, row.media_item, row.last_error), ("linked", item, ""))
        self.assertEqual(item.files.count(), 1)
        self.assertEqual(item.imdb_genres, {"genres": ["Action", "Sci-Fi"],
                                            "interests": ["Action", "Cyberpunk"]})
        self.assertIsNotNone(item.details_fetched_at)
        self.assertTrue(item.parents_guide["categories"])
        self.assertTrue(item.credits.exists())
        self.assertTrue(Tag.objects.filter(name="The Matrix").exists())
        self.assertEqual(self.pages(MATRIX), ["title", "parental_guide"])

    def test_one_fetch_for_all_folders_and_drives(self):
        other = HardDrive.objects.create(label="HDD2", volume_serial="BBBB0002")
        self.folder("Series/Breaking Bad", BAD)
        self.folder("Series/Breaking.Bad.S02", BAD)
        self.folder("Series/Breaking Bad", BAD, drive=other)
        results = self.run_batch()
        self.assertEqual((len(results), len(results[0]["done"])), (1, 3))
        item = MediaItem.objects.get()
        self.assertEqual((item.files.count(), item.folders.count()), (3, 3))
        self.assertEqual(sorted(item.seasons.values_list("season_number", flat=True)),
                         [1, 2, 3, 4, 5])
        self.assertEqual(self.pages(BAD), ["title", "parental_guide"])  # no episodes

    def test_two_sessions_fetch_nothing_twice(self):
        ids = []
        for n in range(1, 6):
            imdb_id = f"tt{n:07d}"
            ids.append(imdb_id)
            self.titles[imdb_id] = {"title": f"Film {n}", "year": 2000}
            self.folder(f"Movies/Film {n}", imdb_id)
        self.assertEqual(len(self.run_batch(size=2)), 2)
        self.assertEqual(MediaItem.objects.count(), 2)
        self.run_batch()
        self.assertEqual(self.run_batch(), [])
        self.assertEqual(MediaItem.objects.count(), 5)
        for imdb_id in ids:
            self.assertEqual(self.pages(imdb_id), ["title", "parental_guide"])

    def test_remaining_counts_titles_not_folders(self):
        self.folder("Movies/The Matrix", MATRIX)
        for n in range(3):
            self.folder(f"Series/Breaking Bad {n}", BAD)
        self.assertEqual(self.post("fetch-next/")["remaining"], 1)

    def test_stored_title_is_linked_without_fetching(self):
        item = MediaItem.objects.create(imdb_id=MATRIX, title_en="Mine")
        row = self.folder("Movies/The Matrix", MATRIX)
        self.post("fetch-next/")
        row.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual((row.state, item.title_en, self.requests), ("linked", "Mine", []))

    def test_block_keeps_the_folder_queued(self):
        row = self.folder("Movies/The Matrix", MATRIX)
        self.block = {(MATRIX, "title")}
        result = self.post("fetch-next/")
        self.assertEqual((result["blocked"], result["cursor"], result["done"]),
                         (True, 0, []))
        row.refresh_from_db()
        self.assertEqual((row.state, row.last_error), ("matched", ""))
        self.assertEqual(MediaItem.objects.count(), 0)
        self.block = set()  # a new token
        self.run_batch()
        row.refresh_from_db()
        self.assertEqual(row.state, "linked")

    def test_guide_blocked_saves_marks_and_stops_then_refresh(self):
        row = self.folder("Movies/The Matrix", MATRIX)
        second = self.folder("Series/Breaking Bad", BAD)
        self.block = {(MATRIX, "parental_guide")}
        results = self.run_batch()
        self.assertEqual((len(results), results[0]["blocked"]), (1, True))
        row.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((row.state, second.state), ("linked", "matched"))
        self.assertTrue(row.last_error.startswith("Incomplete: "), row.last_error)
        self.block = set()
        self.post(f"{row.id}/fetch/")
        row.refresh_from_db()
        self.assertEqual(row.last_error, "")
        self.assertTrue(row.media_item.parents_guide["categories"])

    def test_refresh_updates_but_keeps_your_own_fields(self):
        row = self.folder("Movies/The Matrix", MATRIX)
        self.run_batch()
        MediaItem.objects.update(personal_rating=9, notes="mine", watch_status="watched")
        self.titles[MATRIX]["rating"] = 9.9
        self.post(f"{row.id}/fetch/")
        item = MediaItem.objects.get()
        self.assertEqual((item.imdb_rating, item.personal_rating, item.notes,
                          item.watch_status), (9.9, 9, "mine", "watched"))
        self.assertEqual(item.files.count(), 1)

    def test_unknown_id_is_reported_and_the_batch_goes_on(self):
        bad = self.folder("Movies/Typo", "tt9999999")
        good = self.folder("Movies/The Matrix", MATRIX)
        results = self.run_batch()
        self.assertEqual([r["code"] for r in results], ["imdb_not_found", ""])
        bad.refresh_from_db()
        good.refresh_from_db()
        self.assertEqual((bad.state, good.state), ("matched", "linked"))
        self.assertIn("no title", bad.last_error)

    def test_unlink_returns_to_review_and_keeps_the_title(self):
        row = self.folder("Movies/The Matrix", MATRIX)
        self.run_batch()
        data = self.post(f"{row.id}/unlink/")
        self.assertEqual((data["state"], data["imdb_id"], data["fetchable"]),
                         ("review", "", False))
        self.assertEqual((MediaItem.objects.count(), MediaItem.objects.get().files.count()),
                         (1, 0))
        self.assertEqual(self.post("step/")["done"], [])  # not relinked by itself
        self.assertEqual(self.run_batch(), [])
        self.post(f"{row.id}/unlink/", expected=400)

    def test_deleted_title_can_be_fetched_again(self):
        row = self.folder("Movies/The Matrix", MATRIX)
        self.run_batch()
        MediaItem.objects.get().delete()
        row.refresh_from_db()
        self.assertEqual(row.state, "matched")
        self.run_batch()
        self.assertEqual(MediaItem.objects.get().files.count(), 1)

    def test_only_matched_folders_can_be_fetched(self):
        row = self.folder("Movies/New", "", state="new")
        self.post(f"{row.id}/fetch/", expected=400)
        self.assertEqual(self.run_batch(), [])
        self.client.force_authenticate(None)
        self.assertIn(self.client.post("/api/match-queue/fetch-next/").status_code,
                      (401, 403))
