"""P5 tests: on-demand seasons and episodes, and the rollup fixes."""
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .imdb import adapter
from .models import Episode, MediaFile, MediaItem, Season
from .selectors import recompute_season, recompute_series
from .testing_imdb import FakeImdbMixin

SERIES = "tt0903747"  # fake Breaking Bad: seasons 1-5 and "unknown", 62 episodes


def row(number, **extra):
    return {"episode": number, "title": f"Title {number}", "rating": 8.0,
            "votes": 100, "date": (2008, 1, number), **extra}


class SeriesApiCase(FakeImdbMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u"))
        self.item = MediaItem.objects.create(
            imdb_id=SERIES, title_en="Breaking Bad", media_type="series",
            imdb_rating=9.5)
        self.season = Season.objects.create(
            media_item=self.item, season_number=1, title="Season 1")

    def fetch(self, season=None, expect=200):
        season = season or self.season
        response = self.client.post(f"/api/seasons/{season.pk}/fetch-episodes/")
        self.assertEqual(response.status_code, expect, response.data)
        return response.data


class RefreshSeasonsTests(SeriesApiCase):
    def refresh(self, expect=200):
        response = self.client.post(f"/api/media-items/{self.item.pk}/refresh-seasons/")
        self.assertEqual(response.status_code, expect, response.data)
        return response.data

    def test_adds_missing_numeric_seasons_and_total(self):
        data = self.refresh()
        self.assertEqual(data["created"], [2, 3, 4, 5])
        self.assertEqual(
            list(self.item.seasons.values_list("season_number", flat=True)), [1, 2, 3, 4, 5])
        self.item.refresh_from_db()
        self.assertEqual(self.item.episodes_total, 62)
        self.assertEqual(data["series"]["episodes_total"], 62)
        self.assertEqual(len(data["series"]["seasons"]), 5)
        self.assertEqual(self.requests, [(SERIES, "title")])

    def test_never_deletes_or_changes_a_season(self):
        Season.objects.create(media_item=self.item, season_number=9, title="Mine")
        self.season.title = "Renamed"
        self.season.save()
        self.refresh()
        self.assertEqual(Season.objects.get(season_number=9).title, "Mine")
        self.assertEqual(Season.objects.get(season_number=1).title, "Renamed")

    def test_second_refresh_creates_nothing(self):
        self.refresh()
        self.assertEqual(self.refresh()["created"], [])

    def test_movie_is_refused(self):
        self.item.media_type = "movie"
        self.item.save()
        self.assertEqual(self.refresh(400)["code"], "bad_request")

    def test_blocked_is_503(self):
        self.block.add((SERIES, "title"))
        self.assertEqual(self.refresh(503)["code"], "imdb_blocked")
        self.assertEqual(self.item.seasons.count(), 1)

    def test_requires_login(self):
        response = APIClient().post(f"/api/media-items/{self.item.pk}/refresh-seasons/")
        self.assertEqual(response.status_code, 401)


class FetchEpisodesTests(SeriesApiCase):
    def test_fills_an_empty_season(self):
        self.episodes[(SERIES, "1")] = [row(1), row(2), row(3)]
        data = self.fetch()
        self.assertEqual((data["created"], data["updated"]), (3, 0))
        self.assertEqual(data["season"]["episode_count"], 3)
        self.assertEqual(
            [e["title"] for e in data["season"]["episodes"]],
            ["Title 1", "Title 2", "Title 3"])
        self.assertEqual(data["season"]["episodes"][0]["air_date"], "2008-01-01")
        self.assertIsNotNone(data["season"]["episodes_synced_at"])
        self.assertEqual(self.requests, [(SERIES, "episodes_1")])

    def test_fetching_again_keeps_status_rating_and_files(self):
        self.episodes[(SERIES, "1")] = [row(1), row(2)]
        self.fetch()
        ep = Episode.objects.get(season=self.season, episode_number=1)
        ep.watch_status, ep.personal_rating = "watched", 9.0
        ep.save()
        file = MediaFile.objects.create(
            media_item=self.item, file_path="/x/e1.mkv", episode=ep)
        self.episodes[(SERIES, "1")] = [row(1, rating=7.5, votes=250), row(2)]
        data = self.fetch()
        self.assertEqual((data["created"], data["updated"]), (0, 1))
        ep.refresh_from_db()
        file.refresh_from_db()
        self.assertEqual((ep.watch_status, ep.personal_rating), ("watched", 9.0))
        self.assertEqual((ep.imdb_rating, ep.imdb_votes), (7.5, 250))
        self.assertEqual(file.episode_id, ep.id)
        self.assertEqual(data["season"]["watched_count"], 1)
        self.item.refresh_from_db()
        self.assertEqual(self.item.watch_status, "watching")

    def test_season_year_comes_from_the_earliest_air_date_when_blank(self):
        self.episodes[(SERIES, "1")] = [
            row(2, date=(2009, 3, 1)), row(1, date=(2008, 1, 20))]
        self.assertEqual(self.fetch()["season"]["year"], 2008)

    def test_season_year_already_set_is_kept(self):
        self.season.year = 2000
        self.season.save()
        self.episodes[(SERIES, "1")] = [row(1, date=(2008, 1, 20))]
        self.assertEqual(self.fetch()["season"]["year"], 2000)

    def test_series_imdb_rating_is_kept(self):
        self.episodes[(SERIES, "1")] = [row(1, rating=1.0), row(2, rating=2.0)]
        data = self.fetch()
        self.item.refresh_from_db()
        self.assertEqual(self.item.imdb_rating, 9.5)
        self.assertEqual(data["series"]["imdb_rating"], 9.5)
        self.assertEqual(data["season"]["avg_imdb_rating"], 1.5)

    def test_placeholder_title_is_replaced_but_an_edited_one_is_kept(self):
        Episode.objects.create(season=self.season, episode_number=1, title="Episode 1")
        Episode.objects.create(season=self.season, episode_number=2, title="My name")
        Episode.objects.create(season=self.season, episode_number=3, title="",
                               imdb_id="tt1", air_date="2001-02-03")
        self.episodes[(SERIES, "1")] = [row(1), row(2), row(3, id="tt2")]
        self.fetch()
        titles = dict(Episode.objects.values_list("episode_number", "title"))
        self.assertEqual(titles, {1: "Title 1", 2: "My name", 3: "Title 3"})
        third = Episode.objects.get(episode_number=3)
        self.assertEqual((third.imdb_id, str(third.air_date)), ("tt1", "2001-02-03"))

    def test_local_only_episode_is_kept_with_a_warning(self):
        Episode.objects.create(season=self.season, episode_number=7, title="Extra")
        self.episodes[(SERIES, "1")] = [row(1)]
        data = self.fetch()
        self.assertTrue(Episode.objects.filter(episode_number=7).exists())
        self.assertTrue(any("episode 7" in w for w in data["warnings"]))

    def test_manual_series_status_survives_when_nothing_is_watched(self):
        self.item.watch_status = "watched"
        self.item.save()
        self.episodes[(SERIES, "1")] = [row(1), row(2)]
        data = self.fetch()
        self.assertEqual(data["series"]["watch_status"], "watched")

    def test_unaired_episode_zero_is_kept_but_not_counted(self):
        self.episodes[(SERIES, "1")] = [row(0), row(1), row(2)]
        data = self.fetch()
        self.assertEqual(
            [e["episode_number"] for e in data["season"]["episodes"]], [0, 1, 2])
        self.assertEqual(data["season"]["episode_count"], 2)
        ep0 = Episode.objects.get(episode_number=0)
        ep0.watch_status = "watched"
        ep0.save()
        recompute_season(self.season)
        recompute_series(self.item)
        self.season.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual((self.season.episode_count, self.season.watched_count), (2, 0))
        self.assertEqual(self.item.watch_status, "unwatched")

    def test_unaired_episode_cannot_be_toggled(self):
        ep0 = Episode.objects.create(season=self.season, episode_number=0)
        response = self.client.post(f"/api/episodes/{ep0.pk}/toggle/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["code"], "bad_request")
        ep0.refresh_from_db()
        self.assertEqual(ep0.watch_status, "unwatched")
        ep1 = Episode.objects.create(season=self.season, episode_number=1)
        self.assertEqual(
            self.client.post(f"/api/episodes/{ep1.pk}/toggle/").status_code, 200)

    def test_rollups_ignore_episode_zero_ratings(self):
        Episode.objects.create(season=self.season, episode_number=0, imdb_rating=1.0)
        Episode.objects.create(season=self.season, episode_number=1, imdb_rating=8.0)
        recompute_season(self.season)
        self.assertEqual(self.season.avg_imdb_rating, 8.0)

    def test_episode_without_a_number_is_skipped(self):
        self.episodes[(SERIES, "1")] = [row(1), row("x", date=None)]
        data = self.fetch()
        self.assertEqual(data["created"], 1)
        self.assertTrue(any("without a number" in w for w in data["warnings"]))

    def test_cut_off_season_warns(self):
        self.episodes[(SERIES, "1")] = [row(1)]
        self.episodes_have_next.add((SERIES, "1"))
        self.assertTrue(any("cut off" in w for w in self.fetch()["warnings"]))

    def test_empty_answer_is_not_marked_loaded(self):
        data = self.fetch()
        self.assertIsNone(data["season"]["episodes_synced_at"])
        self.assertTrue(any("no episodes" in w for w in data["warnings"]))

    def test_other_season_on_the_page_is_refused(self):
        self.episodes[(SERIES, "1")] = [row(1, season="2")]
        self.assertEqual(self.fetch(expect=502)["code"], "imdb_error")
        self.assertEqual(Episode.objects.count(), 0)

    def test_blocked_is_503_and_changes_nothing(self):
        self.block.add((SERIES, "episodes_1"))
        self.assertEqual(self.fetch(expect=503)["code"], "imdb_blocked")
        self.season.refresh_from_db()
        self.assertIsNone(self.season.episodes_synced_at)

    def test_movie_is_refused(self):
        self.item.media_type = "movie"
        self.item.save()
        self.assertEqual(self.fetch(expect=400)["code"], "bad_request")

    def test_unknown_title_is_404(self):
        self.item.imdb_id = "tt7777777"
        self.item.save()
        self.assertEqual(self.fetch(expect=404)["code"], "imdb_not_found")


class SeasonListAdapterTests(FakeImdbMixin, TestCase):
    def test_title_without_a_season_list_asks_the_episodes_page(self):
        self.titles["tt0133093"]["type"] = "tvSeries"
        result = adapter.scrape_season_list("tt0133093")
        self.assertEqual(result["season_numbers"], [])
        self.assertIn("No season list found", result["warnings"])
        self.assertEqual(
            self.requests, [("tt0133093", "title"), ("tt0133093", "episodes")])


class SyncSeasonsTests(TestCase):
    """F6: saving the edit form must not replace episodes or detach files."""

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create_user("u"))
        self.item = MediaItem.objects.create(
            imdb_id="tt0000009", title_en="Show", media_type="series")
        self.season = Season.objects.create(media_item=self.item, season_number=1)
        self.ep1 = Episode.objects.create(
            season=self.season, episode_number=1, title="One", watch_status="watched")
        self.ep2 = Episode.objects.create(season=self.season, episode_number=2, title="Two")
        self.file = MediaFile.objects.create(
            media_item=self.item, file_path="/x/e1.mkv", episode=self.ep1)

    def save(self, seasons, method="put"):
        data = {"imdb_id": "tt0000009", "title_en": "Show", "media_type": "series",
                "season_payloads": seasons}
        response = getattr(self.client, method)(
            f"/api/media-items/{self.item.pk}/", data, format="json")
        self.assertEqual(response.status_code, 200, response.data)

    def test_save_keeps_row_ids_and_file_links(self):
        self.save([{"season_number": 1, "title": "S1", "episodes": [
            {"episode_number": 1, "title": "One", "watch_status": "watched"},
            {"episode_number": 2, "title": "Two edited", "watch_status": "unwatched"},
        ]}])
        self.season.refresh_from_db()
        self.assertEqual(self.season.title, "S1")
        self.assertEqual(Episode.objects.get(pk=self.ep2.pk).title, "Two edited")
        self.file.refresh_from_db()
        self.assertEqual(self.file.episode_id, self.ep1.id)
        self.assertEqual((self.season.episode_count, self.season.watched_count), (2, 1))

    def test_edit_form_put_with_files_keeps_episode_links(self):
        """What the series edit form sends: seasons and files together."""
        data = {"imdb_id": "tt0000009", "title_en": "Show", "media_type": "series",
                "season_payloads": [{"season_number": 1, "episodes": [
                    {"episode_number": 1, "title": "One"},
                    {"episode_number": 2, "title": "Two"}]}],
                "file_payloads": [{"file_path": "/x/e1.mkv", "episode": self.ep1.pk}]}
        response = self.client.put(
            f"/api/media-items/{self.item.pk}/", data, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        file = self.item.files.get()
        self.assertEqual(file.episode_id, self.ep1.pk)

    def test_missing_fields_keep_their_stored_values(self):
        self.save([{"season_number": 1, "episodes": [{"episode_number": 1}]}],
                  method="patch")
        self.ep1.refresh_from_db()
        self.assertEqual((self.ep1.title, self.ep1.watch_status), ("One", "watched"))

    def test_rows_missing_from_the_payload_are_deleted(self):
        Season.objects.create(media_item=self.item, season_number=2)
        self.save([{"season_number": 1, "episodes": [{"episode_number": 1}]}])
        self.assertFalse(Episode.objects.filter(pk=self.ep2.pk).exists())
        self.assertFalse(Season.objects.filter(season_number=2).exists())
        self.assertTrue(Episode.objects.filter(pk=self.ep1.pk).exists())

    def test_new_season_and_episode_are_created(self):
        self.save([
            {"season_number": 1, "episodes": [{"episode_number": 1}, {"episode_number": 2}]},
            {"season_number": 2, "episodes": [{"episode_number": 1, "title": "New"}]},
        ])
        self.assertEqual(Episode.objects.get(season__season_number=2).title, "New")

    def test_series_imdb_rating_survives_a_scan_rollup(self):
        self.item.imdb_rating = 9.1
        self.item.save()
        Episode.objects.filter(pk=self.ep1.pk).update(imdb_rating=5.0)
        recompute_season(self.season)
        recompute_series(self.item)
        self.item.refresh_from_db()
        self.assertEqual(self.item.imdb_rating, 9.1)
