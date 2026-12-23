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
                {"name": {"id": "nm0000001", "nameText": {"text": "Ada Example"}}}]},
                {"grouping": {"text": "Writers"}, "credits": [
                    {"name": {"id": "nm0000003", "nameText": {"text": "Cy Writer"}}}]}],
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


def _episodes_page(rows, has_next=False):
    """rows: [{"episode": 1, "id": "tt1", "title": "Pilot", "rating": 8.1,
    "votes": 10, "date": (2008, 1, 20), "season": "1"}]"""
    items = []
    for row in rows:
        item = {"id": row.get("id", f"tt9{str(row['episode']).zfill(6)}"),
                "season": str(row.get("season", "1")),
                "episode": str(row["episode"]),
                "titleText": row.get("title", f"Ep {row['episode']}"),
                "aggregateRating": row.get("rating"),
                "voteCount": row.get("votes")}
        if row.get("date"):
            year, month, day = row["date"]
            item["releaseDate"] = {"year": year, "month": month, "day": day}
        items.append(item)
    return {"props": {"pageProps": {"contentData": {"section": {
        "episodes": {"items": items, "total": len(items), "hasNextPage": has_next}}}}}}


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
    set of (imdb id, page) pairs to block, for example ("tt0903747", "title").
    Season pages: ``self.episodes[("tt0903747", "1")] = [{"episode": 1, ...}]``
    (see ``_episodes_page``); an unset season has no episodes. A page label is
    "episodes_<season>"."""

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
        self.episodes = {}   # {("tt...", "1"): [row, ...]}
        self.episodes_have_next = set()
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
            if label.startswith("episodes"):
                key = (imdb_id, label.partition("_")[2])
                return _episodes_page(
                    self.episodes.get(key, []), key in self.episodes_have_next)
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
