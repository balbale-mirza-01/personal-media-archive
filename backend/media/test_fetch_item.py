"""Fetching details for a title that is already in the catalog. IMDb is faked."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import MediaItem
from .testing_imdb import FakeImdbMixin

MATRIX = "tt0133093"


class FetchItemTests(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))

    def fetch(self, item, expected=200, **data):
        response = self.client.post(f"/api/media-items/{item.pk}/fetch/", data, format="json")
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def test_refresh_keeps_what_the_user_wrote(self):
        item = MediaItem.objects.create(
            imdb_id=MATRIX, title_en="my name", notes="mine", personal_rating=9,
            watch_status="watched")
        result = self.fetch(item)
        self.assertEqual((result["error"], result["item"]["title_en"]), ("", "The Matrix"))
        item.refresh_from_db()
        self.assertEqual((item.notes, item.personal_rating, item.watch_status),
                         ("mine", 9, "watched"))
        self.assertIsNotNone(item.details_fetched_at)
        self.assertEqual(MediaItem.objects.count(), 1)

    def test_title_without_an_id_takes_the_chosen_one(self):
        item = MediaItem.objects.create(imdb_id="local-1", title_en="matrix")
        self.fetch(item, 400)
        self.fetch(item, 400, imdb_id="nonsense")
        result = self.fetch(item, imdb_id=f"https://www.imdb.com/title/{MATRIX}/")
        self.assertEqual(result["item"]["imdb_id"], MATRIX)
        self.assertEqual(result["item"]["id"], str(item.pk))
        self.assertEqual(MediaItem.objects.count(), 1)

    def test_an_id_that_another_title_has_is_not_merged(self):
        other = MediaItem.objects.create(imdb_id=MATRIX, title_en="The Matrix")
        item = MediaItem.objects.create(imdb_id="local-1", title_en="matrix")
        result = self.fetch(item, imdb_id=MATRIX)
        self.assertEqual((result["code"], result["existing_id"]), ("duplicate", str(other.pk)))
        self.assertEqual(self.requests, [])
        item.refresh_from_db()
        self.assertEqual(item.imdb_id, "local-1")

    def test_a_failed_fetch_changes_nothing(self):
        item = MediaItem.objects.create(imdb_id="local-1", title_en="matrix")
        result = self.fetch(item, imdb_id="tt9999999")
        self.assertTrue(result["error"])
        item.refresh_from_db()
        self.assertEqual((item.imdb_id, item.title_en), ("local-1", "matrix"))
