"""Catalog Import: every column, bad cells, stand-in ids."""
from .models import MediaItem
from .test_m2 import ApiTestCase

FULL = {
    "imdb_id": "tt0133093", "title_english": "The Matrix", "title_original": "Matrix",
    "type": "movie", "release_year": "1999", "end_year": "1999", "runtime": "136",
    "imdb_rating": "8.7", "imdb_votes": "2,100,000", "personal_rating": "9",
    "mpa_rating": "R", "aspect_ratio": "2.39:1", "languages": "English; French",
    "countries": "United States, Australia", "plot_summary": "A hacker.",
    "watch_status": "On Hold", "watchlists": "With Wife", "notes": "Blu-ray",
    "genres": "Action; Sci-Fi", "tags": "favourite",
}


def lists_of(item):
    return sorted(item.watchlist_entries.values_list("watchlist__name", flat=True))


class CatalogImportTests(ApiTestCase):
    def send(self, rows, mode="skip"):
        response = self.client.post(
            "/api/bulk-import/", {"rows": rows, "mode": mode}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_every_column_is_saved(self):
        result = self.send([FULL])
        self.assertEqual((result["created"], result["errors"], result["warnings"]),
                         (1, [], []))
        item = MediaItem.objects.get()
        expected = {
            "imdb_id": "tt0133093", "title_en": "The Matrix", "title_original": "Matrix",
            "media_type": "movie", "year": 1999, "end_year": 1999, "runtime_minutes": 136,
            "imdb_rating": 8.7, "imdb_votes": 2100000, "personal_rating": 9.0,
            "mpa_rating": "R", "aspect_ratio": "2.39:1",
            "languages": ["English", "French"],
            "countries": ["United States", "Australia"], "synopsis": "A hacker.",
            "watch_status": "on_hold", "notes": "Blu-ray",
        }
        for name, value in expected.items():
            self.assertEqual(getattr(item, name), value, name)
        self.assertEqual(lists_of(item), ["With Wife"])
        self.assertEqual(sorted(item.genres.values_list("name", flat=True)),
                         ["Action", "Sci-Fi"])
        self.assertEqual(list(item.tags.values_list("name", flat=True)), ["favourite"])

    def test_update_overwrites_but_empty_cells_do_not_erase(self):
        self.send([FULL])
        empty = {key: "" for key in FULL}
        row = {**empty, "imdb_id": "tt0133093", "imdb_rating": "7.1",
               "personal_rating": "0"}
        self.assertEqual(self.send([row], "update")["updated"], 1)
        item = MediaItem.objects.get()
        self.assertEqual((item.imdb_rating, item.personal_rating, item.synopsis,
                          item.title_en, item.watch_status, item.languages),
                         (7.1, 9.0, "A hacker.", "The Matrix", "on_hold",
                          ["English", "French"]))

    def test_bad_cells_are_reported_and_the_rest_saved(self):
        result = self.send([{
            "title_english": "Heat", "release_year": "1995", "imdb_rating": "8,3",
            "watch_status": "seen", "runtime": "170 min", "imdb_id": "nonsense",
            "personal_rating": "11", "type": "podcast", "imdb_votes": "nan",
        }])
        self.assertEqual((result["created"], result["errors"]), (1, []))
        self.assertEqual(len(result["warnings"]), 7)
        item = MediaItem.objects.get()
        self.assertEqual((item.year, item.imdb_rating, item.runtime_minutes,
                          item.watch_status, item.media_type),
                         (1995, None, None, "unwatched", "movie"))

    def test_a_row_without_title_or_id_fails_alone(self):
        result = self.send([{"release_year": "1995"}, {"title_english": "Heat"}])
        self.assertEqual(result["created"], 1)
        self.assertEqual(result["errors"][0]["row"], 0)

    def test_rows_without_an_id_get_a_local_one(self):
        self.send([{"title_english": "One"}, {"title_english": "Two"}])
        self.assertEqual(sorted(MediaItem.objects.values_list("imdb_id", flat=True)),
                         ["local-1", "local-2"])
        # A later import with the real id replaces the stand-in.
        result = self.send([{"title_english": "One", "imdb_id": "tt0000111"}], "update")
        self.assertEqual(result["updated"], 1)
        self.assertEqual(MediaItem.objects.get(title_en="One").imdb_id, "tt0000111")

    def test_a_local_id_from_elsewhere_does_not_take_over_another_title(self):
        self.send([{"title_english": "One"}])
        result = self.send([{"title_english": "Other", "imdb_id": "local-1"}], "update")
        self.assertEqual(result["created"], 1)
        self.assertEqual(MediaItem.objects.get(title_en="One").imdb_id, "local-1")
        again = self.send([{"title_english": "One", "imdb_id": "local-1"}], "create")
        self.assertEqual((again["created"], again["errors"]), (1, []))

    def test_a_different_id_is_kept_and_reported(self):
        self.send([{"title_english": "Heat", "imdb_id": "tt0113277"}])
        result = self.send([{"title_english": "Heat", "imdb_id": "tt0000222"}], "update")
        self.assertEqual(MediaItem.objects.get().imdb_id, "tt0113277")
        self.assertIn("tt0113277", result["warnings"][0]["message"])

    def test_imdb_is_not_asked_about_a_local_id(self):
        self.send([{"title_english": "Show", "type": "tv series"}])
        item = MediaItem.objects.get()
        self.assertEqual(item.media_type, "series")
        response = self.client.post(f"/api/media-items/{item.pk}/refresh-seasons/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("no IMDb id", response.json()["error"])
