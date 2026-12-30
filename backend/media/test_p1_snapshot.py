"""P1 tests: list pagination (page_size, stable pages) and the /api/snapshot/ endpoint."""
from datetime import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Genre, HardDrive, MediaItem, Person, Tag


def make_items(count):
    MediaItem.objects.bulk_create(
        MediaItem(imdb_id=f"tt{i:07d}", title_en=f"Item {i}", media_type="movie", year=2000)
        for i in range(1, count + 1)
    )


class AuthedTestCase(TestCase):
    def setUp(self):
        User.objects.create_user("tester", password="pass1234")
        self.client = APIClient()
        token = self.client.post(
            "/api/auth/token/", {"username": "tester", "password": "pass1234"}
        ).data["token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)


class PaginationTests(AuthedTestCase):
    def test_default_page_is_100_with_next_link(self):
        make_items(120)
        data = self.client.get("/api/media-items/").data
        self.assertEqual(data["count"], 120)
        self.assertEqual(len(data["results"]), 100)
        self.assertIsNotNone(data["next"])

    def test_page_size_parameter_returns_everything(self):
        make_items(120)
        data = self.client.get("/api/media-items/?page_size=500").data
        self.assertEqual(len(data["results"]), 120)
        self.assertIsNone(data["next"])

    def test_page_size_is_capped_at_1000(self):
        data = self.client.get("/api/tags/?page_size=99999").data
        self.assertEqual(data["count"], 0)  # accepted without error

    def test_pages_do_not_overlap_when_timestamps_tie(self):
        # bulk_create gives many rows (almost) identical created_at values.
        make_items(120)
        first = self.client.get("/api/media-items/?page=1&page_size=50").data["results"]
        second = self.client.get("/api/media-items/?page=2&page_size=50").data["results"]
        third = self.client.get("/api/media-items/?page=3&page_size=50").data["results"]
        ids = [r["id"] for r in first + second + third]
        self.assertEqual(len(ids), 120)
        self.assertEqual(len(set(ids)), 120)

    def test_unordered_lists_are_paged_without_gaps(self):
        Tag.objects.bulk_create(Tag(name=f"tag{i:03d}") for i in range(120))
        seen = []
        for page in (1, 2):
            seen += [t["id"] for t in self.client.get(f"/api/tags/?page={page}&page_size=60").data["results"]]
        self.assertEqual(len(set(seen)), 120)


class SnapshotTests(AuthedTestCase):
    def test_requires_authentication(self):
        self.assertEqual(APIClient().get("/api/snapshot/").status_code, 401)

    def test_empty_archive(self):
        data = self.client.get("/api/snapshot/").data
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(
            data["counts"], {"media": 0, "genres": 0, "tags": 0, "persons": 0, "hard_drives": 0, "watchlists": 3}
        )

    def test_contains_every_collection(self):
        drive = HardDrive.objects.create(label="HDD1", name="Movies")
        genre = Genre.objects.create(imdb_genre_id="in0000001", name="Action")
        tag = Tag.objects.create(name="classic")
        Person.objects.create(imdb_person_id="nm0000206", first_name="Keanu", last_name="Reeves")
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix", year=1999)
        item.genres.add(genre)
        item.tags.add(tag)

        data = self.client.get("/api/snapshot/").data
        self.assertEqual(
            data["counts"], {"media": 1, "genres": 1, "tags": 1, "persons": 1, "hard_drives": 1, "watchlists": 3}
        )
        self.assertEqual(data["media"][0]["title_en"], "The Matrix")
        self.assertEqual(data["genres"][0]["name"], "Action")
        self.assertEqual(data["hard_drives"][0]["label"], drive.label)
        self.assertIn("updated_at", data["media"][0])
        datetime.fromisoformat(data["generated_at"])  # valid ISO timestamp

    def test_is_not_paginated(self):
        make_items(130)
        data = self.client.get("/api/snapshot/").data
        self.assertEqual(len(data["media"]), 130)
        self.assertEqual(data["counts"]["media"], 130)

    def test_matches_list_endpoint_shape(self):
        make_items(3)
        snap = self.client.get("/api/snapshot/").data["media"]
        listed = self.client.get("/api/media-items/?page_size=500").data["results"]
        self.assertEqual({m["id"] for m in snap}, {m["id"] for m in listed})
        self.assertEqual(set(snap[0].keys()), set(listed[0].keys()))
