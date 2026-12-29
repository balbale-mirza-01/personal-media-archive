"""A blank IMDb id is never filled with a made-up one; scan rows name the title."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from . import test_m4
from .models import MediaFile, MediaFolder, MediaItem, Person
from .test_m4 import FILM


class BlankIdTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u", password="p"))

    def send(self, method, url, expected, **data):
        response = getattr(self.client, method)(url, data, format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data

    def title(self, expected=201, **data):
        return self.send("post", "/api/media-items/", expected,
                         media_type="movie", title_en="Home video", **data)

    def test_titles_get_local_ids(self):
        first = self.title(imdb_id="")
        second = self.title()
        self.assertEqual([first["imdb_id"], second["imdb_id"]], ["local-1", "local-2"])
        url = f"/api/media-items/{first['id']}/"
        # Saving a blank field again keeps the stand-in; a real id replaces it.
        self.assertEqual(self.send("patch", url, 200, imdb_id="")["imdb_id"], "local-1")
        self.assertEqual(self.send("patch", url, 200, title_en="New")["imdb_id"], "local-1")
        self.assertEqual(self.send("patch", url, 200, imdb_id="tt0133093")["imdb_id"],
                         "tt0133093")
        self.assertEqual(self.send("patch", url, 200, imdb_id="")["imdb_id"], "local-3")

    def test_persons_get_local_ids(self):
        url = "/api/persons/"
        first = self.send("post", url, 201, first_name="A", imdb_person_id="")
        second = self.send("post", url, 201, first_name="B")
        self.assertEqual([first["imdb_person_id"], second["imdb_person_id"]],
                         ["local-1", "local-2"])
        one = f"{url}{first['id']}/"
        self.assertEqual(
            self.send("patch", one, 200, imdb_person_id="")["imdb_person_id"], "local-1")
        self.send("patch", one, 200, imdb_person_id="nm0000206")
        self.send("post", url, 400, first_name="C", imdb_person_id="nm0000206")
        self.assertEqual(Person.objects.count(), 2)


class ScanRowTests(TestCase):
    write, plug, call, setUp = (test_m4.ScanTests.write, test_m4.ScanTests.plug,
                                test_m4.ScanTests.call, test_m4.ScanTests.setUp)

    def test_a_linked_folder_carries_the_title_id(self):
        item = MediaItem.objects.create(imdb_id="tt0133093", title_en="The Matrix",
                                        media_type="movie")
        self.call("add", paths=[FILM])
        MediaFolder.objects.update(media_item=item, state="linked")
        MediaFile.objects.update(media_item=item)
        row = next(i for i in self.call("scan")["items"] if i["path"] == FILM)
        self.assertEqual((row["linked_id"], row["linked_title"]),
                         (str(item.id), "The Matrix"))
