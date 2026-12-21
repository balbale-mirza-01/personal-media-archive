"""P8 tests: the adapter and the app against real (trimmed) IMDb pages.

The fixtures in ``fixtures_imdb/real/`` are real ``__NEXT_DATA__`` pages for
Game of Thrones (tt0944947), The Matrix (tt0133093) and Chernobyl (tt7366338),
cut down to what ``imdb_data_map.json`` reads (see
``fixtures_imdb/build_real_fixtures.py``). If IMDb changes its pages, re-dump,
rebuild the fixtures and these tests show which data-map paths broke.
"""
import json
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .imdb import adapter, imdb_scraper
from .ingest import ingest_selections
from .models import Episode, MediaItem, Season
from .testing_imdb import FakeImdbMixin

REAL = Path(__file__).resolve().parent / "fixtures_imdb" / "real"
GOT, MATRIX, CHERNOBYL = "tt0944947", "tt0133093", "tt7366338"
NAMES = {GOT: "got", MATRIX: "matrix", CHERNOBYL: "chernobyl"}


class RealPagesMixin(FakeImdbMixin):
    """Serve the real fixtures instead of the made-up pages."""

    def setUp(self):
        super().setUp()
        self.real_requests = []

        def next_data(client, url, label):
            imdb_id = re.search(r"tt\d+", url).group()
            self.real_requests.append((imdb_id, label))
            name = NAMES.get(imdb_id)
            page = REAL / f"{name}_{label}.json"
            if not name or not page.exists():
                raise imdb_scraper.NotFoundError("HTTP 404")
            return json.loads(page.read_text(encoding="utf-8"))

        patcher = mock.patch.object(imdb_scraper.Client, "next_data", next_data)
        patcher.start()
        self.addCleanup(patcher.stop)


class RealTitleTests(RealPagesMixin, TestCase):
    def test_movie(self):
        d = adapter.scrape_title_details(MATRIX, with_episodes=False)
        self.assertEqual(d["warnings"], [])
        self.assertEqual((d["title"], d["type"], d["year"]), ("The Matrix", "movie", 1999))
        self.assertEqual((d["imdb_rating"], d["runtime_minutes"], d["mpa_rating"]),
                         (8.7, 136, "R"))
        self.assertTrue(d["poster_url"].startswith("https://"))
        self.assertIsNone(d["episode_count"])
        self.assertEqual(d["season_numbers"], [])
        self.assertEqual([p["name"] for p in d["directors"]],
                         ["Lana Wachowski", "Lilly Wachowski"])
        self.assertIn("Keanu Reeves", [p["name"] for p in d["stars"]])

    def test_movie_genres_and_franchise(self):
        d = adapter.scrape_title_details(MATRIX, with_episodes=False)
        genres = {g["name"]: (g["genre_type"], g["imdb_genre_id"]) for g in d["genres"]}
        self.assertEqual(genres["Action"], ("main", "in0000001"))
        self.assertEqual(genres["Cyberpunk"], ("sub", "in0000159"))
        self.assertNotIn("The Matrix", genres)
        self.assertEqual([f["name"] for f in d["franchises"]], ["The Matrix"])

    def test_long_series(self):
        d = adapter.scrape_title_details(GOT, with_episodes=False)
        self.assertEqual((d["title"], d["type"], d["year"], d["end_year"]),
                         ("Game of Thrones", "series", 2011, 2019))
        self.assertEqual(d["season_numbers"], [str(n) for n in range(1, 9)])
        self.assertEqual(d["episode_count"], 74)  # 73 aired + the un-aired pilot
        self.assertEqual(d["seasons"], [])
        self.assertEqual(d["warnings"], [])

    def test_miniseries(self):
        d = adapter.scrape_title_details(CHERNOBYL, with_episodes=False)
        self.assertEqual(d["type"], "series")
        self.assertEqual((d["season_numbers"], d["episode_count"]), (["1"], 5))
        self.assertEqual([p["name"] for p in d["creators"]], ["Craig Mazin"])
        genres = {g["name"]: g["imdb_genre_id"] for g in d["genres"]}
        self.assertIsNone(genres["Thriller"])  # a main genre IMDb gives no id for

    def test_unknown_title(self):
        self.assertIsNone(adapter.scrape_title_details("tt0000001", with_episodes=False))


class RealParentalGuideTests(RealPagesMixin, TestCase):
    def test_every_category_has_a_severity_and_comments(self):
        for imdb_id in (MATRIX, GOT, CHERNOBYL):
            cats = adapter.scrape_parental_guide(imdb_id)["categories"]
            self.assertEqual(
                set(cats), {"sex_nudity", "violence_gore", "profanity",
                            "alcohol_drugs", "frightening_intense"}, imdb_id)
            for key, cat in cats.items():
                self.assertTrue(cat["severity"], (imdb_id, key))
                self.assertTrue(cat["label"], (imdb_id, key))

    def test_known_severities(self):
        cats = adapter.scrape_parental_guide(GOT)["categories"]
        self.assertEqual(cats["sex_nudity"]["severity"], "Severe")
        cats = adapter.scrape_parental_guide(MATRIX)["categories"]
        self.assertEqual(cats["violence_gore"]["severity"], "Moderate")

    def test_summary_has_no_spoiler_text(self):
        raw = json.loads((REAL / "got_parental_guide.json").read_text(encoding="utf-8"))
        spoilers = [i["text"] for c in raw["props"]["pageProps"]["contentData"]["categories"]
                    for i in c.get("items", []) if i.get("isSpoiler")]
        cats = adapter.scrape_parental_guide(GOT)["categories"]
        for cat in cats.values():
            for text in spoilers:
                self.assertNotIn(text, cat["summary"])


class RealEpisodesTests(RealPagesMixin, TestCase):
    def test_every_season_matches_the_listed_total(self):
        listed = adapter.scrape_season_list(GOT)
        self.assertEqual(listed["episode_total"], 74)
        counts = {}
        for n in listed["season_numbers"]:
            data = adapter.scrape_season_episodes(GOT, n)
            self.assertEqual(data["warnings"], [], n)
            counts[n] = len(data["episodes"])
        self.assertEqual(counts, {"1": 11, "2": 10, "3": 10, "4": 10,
                                  "5": 10, "6": 10, "7": 7, "8": 6})
        self.assertEqual(sum(counts.values()), 74)

    def test_unaired_episode_zero(self):
        first = adapter.scrape_season_episodes(GOT, 1)["episodes"][0]
        self.assertEqual(first["number"], 0)
        self.assertIsNone(first["release_date"])
        self.assertIsNone(first["rating"])

    def test_aired_episode_fields(self):
        eps = adapter.scrape_season_episodes(CHERNOBYL, 1)["episodes"]
        self.assertEqual([e["number"] for e in eps], [1, 2, 3, 4, 5])
        self.assertEqual(eps[0]["title"], "1:23:45")
        self.assertEqual(eps[0]["release_date"], "2019-05-06")
        self.assertTrue(eps[0]["id"].startswith("tt"))
        self.assertGreater(eps[0]["votes"], 1000)
        self.assertTrue(all(0 < e["rating"] <= 10 for e in eps))

    def test_one_request_per_season(self):
        adapter.scrape_season_episodes(GOT, 3)
        self.assertEqual(self.real_requests, [(GOT, "episodes_3")])


class RealIngestTests(RealPagesMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u"))

    def test_movie_ingest(self):
        result = ingest_selections([{"imdb_id": MATRIX, "kind": "movie"}])[0]
        self.assertEqual(result["status"], "ok", result)
        item = MediaItem.objects.get(imdb_id=MATRIX)
        self.assertEqual(item.title_en, "The Matrix")
        self.assertEqual(item.tags.get().name, "The Matrix")
        self.assertEqual(item.credits.count() > 4, True)
        self.assertTrue(item.parents_guide)

    def test_series_ingest_then_fetch_season_one(self):
        result = ingest_selections([{"imdb_id": GOT, "kind": "series"}])[0]
        self.assertEqual(result["status"], "ok", result)
        item = MediaItem.objects.get(imdb_id=GOT)
        self.assertEqual(item.episodes_total, 74)
        self.assertEqual(list(item.seasons.values_list("season_number", flat=True)),
                         list(range(1, 9)))
        self.assertEqual(Episode.objects.count(), 0)
        self.assertEqual(item.imdb_rating, 9.2)

        season = item.seasons.get(season_number=1)
        response = self.client.post(f"/api/seasons/{season.pk}/fetch-episodes/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data["created"], response.data["updated"]), (11, 0))
        season.refresh_from_db()
        self.assertEqual(season.episode_count, 10)  # episode 0 is not counted
        self.assertEqual(season.year, 2011)
        self.assertTrue(season.episodes.filter(episode_number=0).exists())
        item.refresh_from_db()
        self.assertEqual(item.imdb_rating, 9.2)

        again = self.client.post(f"/api/seasons/{season.pk}/fetch-episodes/")
        self.assertEqual((again.data["created"], again.data["updated"]), (0, 0))  # nothing changed

    def test_fetch_all_seasons_one_after_another(self):
        ingest_selections([{"imdb_id": GOT, "kind": "series"}])
        for season in Season.objects.order_by("season_number"):
            r = self.client.post(f"/api/seasons/{season.pk}/fetch-episodes/")
            self.assertEqual(r.status_code, 200, (season.season_number, r.data))
        self.assertEqual(Episode.objects.count(), 74)
        self.assertEqual(Episode.objects.exclude(episode_number=0).count(), 73)

    def test_miniseries_ingest(self):
        result = ingest_selections([{"imdb_id": CHERNOBYL, "kind": "series"}])[0]
        self.assertEqual(result["status"], "ok", result)
        item = MediaItem.objects.get(imdb_id=CHERNOBYL)
        self.assertEqual((item.episodes_total, item.seasons.count()), (5, 1))
