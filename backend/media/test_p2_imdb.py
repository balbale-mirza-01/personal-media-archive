"""P2 tests: the media.imdb scraper package. No network and no database."""
import copy
import json
import os
from pathlib import Path
from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from .imdb import adapter, imdb_find, imdb_scraper

FIXTURES = Path(__file__).with_name("fixtures_imdb")
LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@override_settings(CACHES=LOCMEM, IMDB_WAF_TOKEN="", IMDB_USER_AGENT="", IMDB_DATA_MAP="")
class ImdbTestCase(SimpleTestCase):
    """Fake pages by label. A test can change self.pages before calling."""

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("IMDB_WAF_TOKEN", "IMDB_USER_AGENT", "IMDB_DATA_MAP"):
            os.environ.pop(name, None)
        adapter.clear_request_credentials()

        self.pages = {n: fixture(n) for n in ("title", "parental_guide", "episodes_1")}
        self.requested = []

        def next_data(client, url, label):
            self.requested.append(label)
            page = self.pages[label]
            if isinstance(page, Exception):
                raise page
            return copy.deepcopy(page)

        patcher = mock.patch.object(imdb_scraper.Client, "next_data", next_data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def above(self):
        return self.pages["title"]["props"]["pageProps"]["aboveTheFoldData"]


class MappingTests(SimpleTestCase):
    def test_lookup_paths(self):
        data = {"a": {"b": [{"c": 1}, {"c": 2}, None]}}
        self.assertEqual(imdb_scraper.lookup(data, "a.b[].c"), [1, 2])
        self.assertIsNone(imdb_scraper.lookup(data, "a.x.c"))

    def test_extract_fallback_date_html_and_warnings(self):
        warnings = []
        result = imdb_scraper.extract(
            {"new": "A &amp; B", "d": {"year": 2011, "month": 4}},
            {"name": ["old", "new"], "when": {"type": "date", "paths": ["d"]},
             "maybe": {"optional": True, "paths": ["nope"]}, "must": ["nope"]},
            warnings,
        )
        self.assertEqual(result, {"name": "A & B", "when": "2011-04", "maybe": None, "must": None})
        self.assertEqual(warnings, ["Not found: must"])


class DetailsTests(ImdbTestCase):
    def test_series_keeps_seasons_without_fetching_episodes(self):
        details = adapter.scrape_title_details("tt0000001", with_episodes=False)
        self.assertEqual(self.requested, ["title", "parental_guide"])
        self.assertEqual(details["season_numbers"], ["1", "2", "unknown"])
        self.assertEqual(details["season_count"], 2)
        self.assertEqual(details["episode_count"], 4)
        self.assertEqual(details["seasons"], [])
        self.assertEqual(details["type"], "series")
        self.assertEqual(details["title"], "Sample Show & Friends")
        self.assertEqual(details["runtime_minutes"], 57)
        self.assertEqual(details["creators"][0]["first_name"], "Ada")
        self.assertEqual(details["stars"][0]["last_name"], "Van Sample")

    def test_movie_has_no_seasons(self):
        self.above()["titleType"]["id"] = "movie"
        details = adapter.scrape_title_details("tt0000001")
        self.assertEqual(details["season_numbers"], [])
        self.assertIsNone(details["season_count"])
        self.assertEqual(self.requested, ["title", "parental_guide"])

    def test_interests_give_ids_subgenres_and_franchises(self):
        details = adapter.scrape_title_details("tt0000001", with_episodes=False)
        self.assertEqual(
            [(g["name"], g["genre_type"], g["imdb_genre_id"]) for g in details["genres"]],
            [("Action", "main", "in0000001"), ("Sci-Fi", "main", "in0000162"),
             ("Cyberpunk", "sub", "in0000159")],
        )
        self.assertEqual(
            details["franchises"], [{"name": "The Matrix", "imdb_interest_id": "in9000001"}])

    def test_main_genre_without_interest_has_no_id(self):
        self.above()["interests"]["edges"] = []
        details = adapter.scrape_title_details("tt0000001", with_episodes=False)
        self.assertEqual({g["imdb_genre_id"] for g in details["genres"]}, {None})
        self.assertEqual(details["franchises"], [])

    def test_parental_guide_keeps_spoilers_out_of_plain_text(self):
        guide = adapter.scrape_title_details("tt0000001", with_episodes=False)["parents_guide"]
        violence = guide["categories"]["violence_gore"]
        self.assertEqual(violence["score"], 9)
        self.assertNotIn("SPOILER", violence["summary"])
        self.assertNotIn("SPOILER", " ".join(violence["evidence"]))
        self.assertEqual(len(violence["evidence"]), 10)
        self.assertEqual(len(violence["comments"]), 14)
        self.assertTrue(violence["comments"][1]["spoiler"])
        self.assertEqual(guide["categories"]["profanity"]["comments"], [])

    def test_unknown_title_returns_none(self):
        self.pages["title"] = imdb_scraper.NotFoundError("HTTP 404")
        self.assertIsNone(adapter.scrape_title_details("tt0000001"))


class SeasonTests(ImdbTestCase):
    def test_season_list_from_title_page(self):
        result = adapter.scrape_season_list("tt0000001")
        self.assertEqual(result["season_numbers"], ["1", "2", "unknown"])
        self.assertEqual(result["episode_total"], 4)
        self.assertEqual(self.requested, ["title"])

    def test_season_list_falls_back_to_episodes_page(self):
        del self.pages["title"]["props"]["pageProps"]["mainColumnData"]["episodes"]
        self.pages["episodes"] = self.pages["episodes_1"]
        result = adapter.scrape_season_list("tt0000001")
        self.assertEqual(result["season_numbers"], ["1", "2"])
        self.assertEqual(self.requested, ["title", "episodes"])

    def test_season_episodes(self):
        result = adapter.scrape_season_episodes("tt0000001", 1)
        self.assertEqual(self.requested, ["episodes_1"])
        self.assertEqual(result["season"], "1")
        self.assertEqual([e["number"] for e in result["episodes"]], [1, 2])
        self.assertEqual(result["episodes"][0]["release_date"], "2011-04-17")
        self.assertEqual(result["warnings"], [])

    def test_page_of_another_season_is_rejected(self):
        self.pages["episodes_2"] = self.pages["episodes_1"]
        with self.assertRaises(adapter.ImdbScrapeError):
            adapter.scrape_season_episodes("tt0000001", 2)

    def test_cut_off_season_warns(self):
        section = self.pages["episodes_1"]["props"]["pageProps"]["contentData"]["section"]
        section["episodes"]["hasNextPage"] = True
        warnings = adapter.scrape_season_episodes("tt0000001", "1")["warnings"]
        self.assertIn("cut off", warnings[0])

    def test_bad_input_makes_no_request(self):
        for imdb_id, season in (("nm0000001", 1), ("tt0000001", "1&x=2")):
            with self.assertRaises(adapter.ImdbScrapeError):
                adapter.scrape_season_episodes(imdb_id, season)
        self.assertEqual(self.requested, [])


class ConnectionAndCredentialTests(ImdbTestCase):
    def test_check_connection(self):
        result = adapter.check_connection("tt0000001")
        self.assertEqual(
            result, {"ok": True, "title": "Sample Show & Friends", "source": "default"})
        self.assertEqual(self.requested, ["title"])

    def test_check_connection_raises_when_blocked(self):
        self.pages["title"] = imdb_scraper.BlockedError("Blocked")
        with self.assertRaises(adapter.ImdbBlockedError):
            adapter.check_connection("tt0000001")

    def test_saved_credentials_reach_the_client(self):
        adapter.set_request_credentials("a=1; aws-waf-token=abc123; b=2", "UA/1")
        client = adapter._client()
        self.assertEqual(client.session.cookies.get("aws-waf-token"), "abc123")
        self.assertEqual(client.session.headers["User-Agent"], "UA/1")
        self.assertEqual(adapter.credentials_source(), "manual")

    def test_empty_string_removes_a_value_and_clear_removes_all(self):
        adapter.set_request_credentials("abc", "UA/1")
        adapter.set_request_credentials(aws_waf_token="")
        self.assertEqual(adapter.get_request_credentials(), {"user_agent": "UA/1"})
        adapter.clear_request_credentials()
        self.assertEqual(adapter.credentials_source(), "default")


class ClientStatusTests(SimpleTestCase):
    def fetch(self, status, text="", headers=None):
        response = mock.Mock(status_code=status, text=text, headers=headers or {})
        with mock.patch.object(imdb_scraper, "DELAY_SECONDS", 0), \
                mock.patch.object(requests.Session, "get", return_value=response):
            return imdb_scraper.Client("t").next_data("https://example.com/", "x")

    def test_statuses(self):
        for status in (202, 403, 429):
            with self.assertRaises(imdb_scraper.BlockedError):
                self.fetch(status)
        with self.assertRaises(imdb_scraper.NotFoundError):
            self.fetch(404)
        with self.assertRaises(imdb_scraper.ScrapeError):
            self.fetch(200, "<html></html>")
        page = '<script id="__NEXT_DATA__" type="application/json">{"a": 1}</script>'
        self.assertEqual(self.fetch(200, page), {"a": 1})


class FindTests(SimpleTestCase):
    def test_parse_file_names(self):
        info = imdb_find.parse_filename("Frozen.2013.BDRip.1080p.Eng.mkv")
        self.assertEqual((info["titles"], info["year"], info["season"]), (["Frozen"], 2013, None))
        self.assertEqual(imdb_find.parse_filename("1917.2019.mkv")["titles"], ["1917"])
        info = imdb_find.parse_filename("Some Show/S01E02.mkv")
        self.assertEqual((info["titles"], info["season"], info["episode"]), (["Some Show"], 1, 2))

    def test_search_prefers_the_matching_year(self):
        rows = ({"id": "tt0000002", "l": "Dune", "qid": "movie", "y": 1984},
                {"id": "tt0000003", "l": "Dune", "qid": "movie", "y": 2021},
                {"id": "nm0000001", "l": "Dune"})
        with mock.patch.object(imdb_find, "suggest", return_value=rows):
            matches = adapter.scrape_find("Dune", year=2021)
        self.assertEqual([m["imdb_id"] for m in matches], ["tt0000003", "tt0000002"])
