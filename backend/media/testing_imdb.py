"""Test support: a fake IMDb, so tests need no network and no token."""
import os
import re
from unittest import mock

from django.test import override_settings

from .imdb import adapter, imdb_find, imdb_scraper

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


def _interest(entry):
    return {"node": {"id": entry[0], "primaryText": {"text": entry[1]}}}


def _title_page(title):
    seasons = title.get("seasons")
    return {"props": {"pageProps": {
        "aboveTheFoldData": {
            "titleText": {"text": title["title"]},
            "titleType": {"id": title.get("type", "movie")},
            "releaseYear": {"year": title.get("year", 2000)},
            "ratingsSummary": {"aggregateRating": title.get("rating", 8.0), "voteCount": 100},
            "originalTitleText": {"text": title["title"]},
            "certificate": {"rating": "R"},
            "plot": {"plotText": {"plainText": "A made-up plot."}},
            "primaryImage": {"url": "https://example.com/poster.jpg"},
            "genres": {"genres": [{"text": g} for g in title.get("genres", [])]},
            "interests": {"edges": [_interest(i) for i in title.get("interests", [])]},
        },
        "mainColumnData": {
            "cast": {"edges": [{"node": {
                "name": {"id": "nm0000002", "nameText": {"text": "Bo Sample"}},
                "characters": [{"name": "Hero"}]}}]},
            "principalCreditsV2": [{"grouping": {"text": "Director"}, "credits": [
                {"name": {"id": "nm0000001", "nameText": {"text": "Ada Example"}}}]}],
            "episodes": {"seasons": [{"number": n} for n in seasons],
                         "episodes": {"total": title.get("episodes", 0)}} if seasons else None,
        },
    }}}


def _guide_page():
    return {"props": {"pageProps": {"contentData": {"categories": [
        {"id": "VIOLENCE", "title": "Violence & Gore", "spoilerItemsCount": 2,
         "severitySummary": {"text": "Mild"},
         "items": [{"text": "A scuffle.", "isSpoiler": False}]},
    ]}}}}


TITLES = {
    "tt0133093": {"title": "The Matrix", "year": 1999,
                  "genres": ["Action", "Sci-Fi"],
                  "interests": [("in0000001", "Action"), ("in0000159", "Cyberpunk"),
                                ("in9000001", "The Matrix")]},
    "tt0903747": {"title": "Breaking Bad", "year": 2008, "type": "tvSeries",
                  "rating": 9.5, "genres": ["Drama", "Thriller"],
                  "seasons": [1, 2, 3, 4, 5, "unknown"], "episodes": 62},
}


class FakeImdbMixin:
    """Mix into a TestCase. Change ``self.titles`` or set ``self.block`` to a
    set of page names ("title", "parental_guide") of ids to block."""

    def setUp(self):
        super().setUp()
        overrides = override_settings(
            CACHES=LOCMEM, IMDB_WAF_TOKEN="", IMDB_USER_AGENT="", IMDB_DATA_MAP="")
        overrides.enable()
        self.addCleanup(overrides.disable)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("IMDB_WAF_TOKEN", "IMDB_USER_AGENT", "IMDB_DATA_MAP"):
            os.environ.pop(name, None)
        adapter.clear_request_credentials()

        self.titles = {k: dict(v) for k, v in TITLES.items()}
        self.block = set()   # {("tt...", "title")}
        self.requests = []

        def next_data(client, url, label):
            imdb_id = re.search(r"tt\d+", url).group()
            self.requests.append((imdb_id, label))
            if (imdb_id, label) in self.block:
                raise imdb_scraper.BlockedError("Blocked (HTTP 403)")
            if imdb_id not in self.titles:
                raise imdb_scraper.NotFoundError("HTTP 404")
            if label == "title":
                return _title_page(self.titles[imdb_id])
            return _guide_page()

        def suggest(query, timeout=15):
            words = query.lower()
            return tuple(
                {"id": k, "l": v["title"], "y": v.get("year"),
                 "qid": v.get("type", "movie")}
                for k, v in self.titles.items() if v["title"].lower() in words
                or words in v["title"].lower())

        for target, name, fake in ((imdb_scraper.Client, "next_data", next_data),
                                   (imdb_find, "suggest", suggest)):
            patcher = mock.patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
