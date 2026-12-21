"""P3 tests: the app wired to the new scraper."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .bulk_match import bulk_match_lines
from .imdb import adapter
from .ingest import ingest_selections
from .models import Genre, MediaFile, MediaItem, Season, Tag
from .testing_imdb import FakeImdbMixin

MATRIX, BAD = "tt0133093", "tt0903747"


def movie(imdb_id=MATRIX, **extra):
    return {"imdb_id": imdb_id, "kind": "movie", **extra}


class IngestTests(FakeImdbMixin, TestCase):
    def test_genres_ids_and_franchise_tags(self):
        Tag.objects.create(name="the matrix", color="emerald")
        ingest_selections([movie()])
        item = MediaItem.objects.get(imdb_id=MATRIX)
        self.assertEqual(
            {g.name: g.imdb_genre_id for g in item.genres.all()},
            {"Action": "in0000001", "Sci-Fi": None, "Cyberpunk": "in0000159"})
        self.assertEqual([t.name for t in item.tags.all()], ["the matrix"])
        self.assertEqual(Tag.objects.count(), 1)

    def test_several_genres_without_ids(self):
        results = ingest_selections([movie(BAD)])
        self.assertEqual(results[0]["status"], "ok")
        self.assertEqual(Genre.objects.filter(imdb_genre_id=None).count(), 2)

    def test_invented_genre_id_is_replaced_but_a_real_one_is_kept(self):
        Genre.objects.create(name="action", imdb_genre_id="in4821937")
        Genre.objects.create(name="Cyberpunk", imdb_genre_id="in0000999")
        ingest_selections([movie()])
        self.assertEqual(Genre.objects.get(name="action").imdb_genre_id, "in0000001")
        self.assertEqual(Genre.objects.get(name="Cyberpunk").imdb_genre_id, "in0000999")
        self.assertEqual(Genre.objects.count(), 3)

    def test_series_gets_empty_seasons_and_total(self):
        ingest_selections([{"imdb_id": BAD, "kind": "series"}])
        item = MediaItem.objects.get(imdb_id=BAD)
        self.assertEqual(item.episodes_total, 62)
        self.assertEqual(
            list(item.seasons.values_list("season_number", "episode_count")),
            [(n, 0) for n in range(1, 6)])

    def test_scanned_episodes_attach_to_seasons_and_are_counted(self):
        sel = {"imdb_id": BAD, "kind": "series", "seasons": [
            {"season": 1, "episodes": [{"episode": 1, "files": [{"file_path": "/x/e1.mkv"}]}]}]}
        ingest_selections([sel])
        ingest_selections([sel])
        season = Season.objects.get(media_item__imdb_id=BAD, season_number=1)
        self.assertEqual((season.episode_count, season.episodes.count()), (1, 1))
        self.assertEqual(MediaFile.objects.filter(episode__season=season).count(), 1)

    def test_reimport_keeps_a_manual_watch_status(self):
        ingest_selections([{"imdb_id": BAD}])
        MediaItem.objects.update(watch_status="watched")
        ingest_selections([{"imdb_id": BAD}])
        self.assertEqual(MediaItem.objects.get().watch_status, "watched")

    def test_wrong_scan_kind_keeps_the_files(self):
        ingest_selections([movie(BAD, files=[{"file_path": "/x/a.mkv"}])])
        self.assertEqual(MediaFile.objects.count(), 1)

    def test_one_failure_does_not_stop_the_rest(self):
        results = ingest_selections([movie("tt0000404"), movie()])
        self.assertEqual(
            [(r["status"], r["error_code"]) for r in results],
            [("error", "imdb_not_found"), ("ok", None)])
        self.assertEqual(MediaItem.objects.count(), 1)

    def test_block_skips_the_remaining_selections(self):
        self.block.add((BAD, "title"))
        results = ingest_selections([movie(), movie(BAD), movie("tt0000001")])
        self.assertEqual([r["status"] for r in results], ["ok", "error", "skipped"])
        self.assertEqual({r["error_code"] for r in results[1:]}, {"imdb_blocked"})
        self.assertNotIn("tt0000001", [i for i, _ in self.requests])

    def test_block_on_parental_guide_saves_title_and_stops(self):
        ingest_selections([movie()])
        self.block.add((MATRIX, "parental_guide"))
        results = ingest_selections([movie(), movie(BAD)])
        self.assertEqual([r["status"] for r in results], ["ok", "skipped"])
        self.assertTrue(results[0]["blocked"])
        guide = MediaItem.objects.get().parents_guide["categories"]["violence_gore"]
        self.assertEqual(guide["spoiler_count"], 2)  # the stored guide survived


class BulkMatchTests(FakeImdbMixin, TestCase):
    def test_returns_two_values_and_reads_one_page_per_id(self):
        rows, summary = bulk_match_lines([MATRIX, "Breaking.Bad.S01E02.mkv"])
        self.assertEqual([r["status"] for r in rows], ["verified_id", "auto_matched"])
        self.assertEqual(rows[0]["match_title"], "The Matrix")
        self.assertEqual(self.requests, [(MATRIX, "title")])
        self.assertEqual(summary["blocked"], 0)

    def test_no_further_lookups_after_a_block(self):
        self.block.add((MATRIX, "title"))
        rows, summary = bulk_match_lines([MATRIX, BAD])
        self.assertEqual(summary["blocked"], 2)
        self.assertEqual(self.requests, [(MATRIX, "title")])
        self.assertEqual([r["status"] for r in rows], ["verified_id", "verified_id"])


class ApiTests(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        User.objects.create_user("tester", password="pass1234")
        self.client = APIClient()
        token = self.client.post(
            "/api/auth/token/", {"username": "tester", "password": "pass1234"}
        ).data["token"]
        self.client.credentials(HTTP_AUTHORIZATION="Token " + token)

    def test_credentials_are_saved_but_never_returned(self):
        response = self.client.put(
            "/api/imdb/credentials/",
            {"aws_waf_token": "secret-token", "user_agent": "UA/1"}, format="json")
        self.assertEqual(response.data, {
            "has_token": True, "token_length": 12, "user_agent": "UA/1", "source": "manual"})
        self.assertNotIn("secret-token", self.client.get("/api/imdb/credentials/").content.decode())
        self.assertFalse(self.client.delete("/api/imdb/credentials/").data["has_token"])

    def test_credentials_need_login_and_a_single_line(self):
        self.assertEqual(APIClient().get("/api/imdb/credentials/").status_code, 401)
        response = self.client.put(
            "/api/imdb/credentials/", {"user_agent": "a\r\nb"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(adapter.get_request_credentials(), {})

    def test_connection_test_and_error_codes(self):
        self.assertTrue(self.client.post("/api/imdb/test/", {"imdb_id": MATRIX}).data["ok"])
        response = self.client.post("/api/imdb/test/", {"imdb_id": "tt0000404"})
        self.assertEqual((response.status_code, response.data["code"]), (404, "imdb_not_found"))
        self.block.add((MATRIX, "title"))
        response = self.client.post("/api/imdb/test/", {"imdb_id": MATRIX})
        self.assertEqual((response.status_code, response.data["code"]), (503, "imdb_blocked"))
        response = self.client.get(f"/api/imdb/search/?imdb_id={MATRIX}")
        self.assertEqual(response.status_code, 503)

    def test_ingest_reports_blocked(self):
        self.block.add((MATRIX, "title"))
        response = self.client.post("/api/ingest/", {"selections": [movie()]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["blocked"])
        self.assertEqual(
            self.client.post("/api/ingest/", {"selections": ["x"]}, format="json").status_code,
            400)

    def test_genre_id_is_optional_unique_and_validated(self):
        def add(name, gid):
            return self.client.post(
                "/api/genres/", {"name": name, "imdb_genre_id": gid}, format="json")

        self.assertIsNone(add("One", "").data["imdb_genre_id"])
        self.assertEqual(add("Two", None).status_code, 201)
        self.assertEqual(add("Three", "in0000001").status_code, 201)
        self.assertEqual(add("Four", "in0000001").status_code, 400)
        self.assertEqual(add("Five", "abc").status_code, 400)

    def test_bulk_import_genres_have_no_invented_id(self):
        self.client.post("/api/bulk-import/", {"rows": [
            {"title_en": "A", "genres": ["Western", "Noir"]}]}, format="json")
        self.assertEqual(Genre.objects.filter(imdb_genre_id=None).count(), 2)
