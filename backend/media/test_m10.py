"""M10: drive folders travel with the drives, so the offline copy has them."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import HardDrive, MediaFile, MediaFolder, MediaItem


class DriveFolderTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))
        self.drive = HardDrive.objects.create(label="HDD1", volume_serial="AAAA0001")
        self.item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix")
        linked = MediaFolder.objects.create(
            drive=self.drive, relative_path="Movies/The Matrix", kind="movie",
            state="linked", media_item=self.item)
        for name in ("a.mkv", "b.mkv"):
            MediaFile.objects.create(
                media_item=self.item, hard_drive=self.drive, folder=linked,
                file_path=name, relative_path=f"Movies/The Matrix/{name}")
        MediaFolder.objects.create(
            drive=self.drive, relative_path="Series/Unknown Show", kind="series",
            state="review", parsed_title="Unknown Show", parsed_year=2020,
            present=False, candidates=[{"imdb_id": "tt1"}], last_error="secret detail")

    def check(self, row):
        movie, series = row["folders"]
        self.assertEqual(
            (movie["relative_path"], movie["media_item_id"], movie["file_count"],
             movie["present"]),
            ("Movies/The Matrix", str(self.item.pk), 2, True))
        self.assertEqual(
            (series["state"], series["media_item_id"], series["file_count"],
             series["present"], series["parsed_year"]),
            ("review", None, 0, False, 2020))
        self.assertNotIn("candidates", series)
        self.assertNotIn("last_error", series)

    def test_in_the_snapshot_and_the_drive_list(self):
        self.check(self.client.get("/api/snapshot/").data["hard_drives"][0])
        self.check(self.client.get("/api/hard-drives/").data["results"][0])

    def test_each_drive_lists_only_its_own(self):
        HardDrive.objects.create(label="HDD2")
        rows = self.client.get("/api/snapshot/").data["hard_drives"]
        self.assertEqual([len(r["folders"]) for r in rows], [2, 0])

    def test_editing_a_drive_cannot_change_them(self):
        response = self.client.patch(
            f"/api/hard-drives/{self.drive.pk}/", {"name": "x", "folders": []},
            format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.check(response.data)
