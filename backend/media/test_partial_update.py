"""Partial updates (PATCH) keep the fields that were not sent."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import MediaItem


class PartialUpdateTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u"))
        self.item = MediaItem.objects.create(
            imdb_id="tt0000001", title_en="Title", synopsis="Plot",
            parents_guide={"categories": []},
        )

    def patch(self, data):
        response = self.client.patch(
            f"/api/media-items/{self.item.pk}/", data, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.item.refresh_from_db()

    def test_status_only(self):
        self.patch({"watch_status": "watched"})
        self.assertEqual(self.item.watch_status, "watched")
        self.assertEqual(self.item.title_en, "Title")
        self.assertEqual(self.item.synopsis, "Plot")
        self.assertEqual(self.item.parents_guide, {"categories": []})

    def test_watchlist_date(self):
        self.patch({"watchlist_context": "alone", "watchlist_added_at": "2026-01-05"})
        self.assertEqual(self.item.watchlist_added_at.date().isoformat(), "2026-01-05")
        self.patch({"watchlist_context": "none"})
        self.assertIsNone(self.item.watchlist_added_at)
        self.patch({"watchlist_context": "with_wife"})
        self.assertIsNotNone(self.item.watchlist_added_at)
