#!/usr/bin/env python3
"""Match a media file or folder name to an IMDb title (no token needed).

    python imdb_find.py "Frozen.2013.BDRip.1080p.Eng.mkv"
"""
import argparse
import datetime
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import PurePath
from urllib.parse import quote

import requests

URL = "https://v3.sg.media-imdb.com/suggestion/titles/x/{query}.json"
SERIES_TYPES = {"tvSeries", "tvMiniSeries"}
MOVIE_TYPES = {"movie", "tvMovie", "short", "tvShort", "tvSpecial", "video"}
MIN_SCORE = 0.65  # below this a result is not reported as a match

VIDEO_EXT = re.compile(r"\.(mkv|mp4|avi|m4v|mov|wmv|ts|m2ts|mpg|mpeg|webm|iso)$", re.I)
EPISODE = re.compile(
    r"\bS(?P<s1>\d{1,2})(?: ?E(?P<e1>\d{1,3}))?(?:-?E\d{1,3})*\b"  # S01, S01E02
    r"|\b(?P<s2>\d{1,2})x(?P<e2>\d{2,3})\b"                        # 1x02
    r"|\bSeason ?(?P<s3>\d{1,2})\b",                               # Season 1
    re.I,
)
QUALITY = re.compile(
    r"\b(2160p|1080[pi]|720p|576p|480p|4K|UHD|BDRip|BRRip|Blu-?Ray|WEB-?DL|"
    r"WEB-?Rip|HDTV|DVDRip|HDRip|REMUX|x26[45]|H ?26[45]|HEVC)\b",
    re.I,
)
YEAR = re.compile(r"\b(19\d\d|20\d\d)\b")


# --- File name parsing ------------------------------------------------------
def _parse_name(name):
    text = VIDEO_EXT.sub("", name)
    text = " ".join(re.sub(r"[._\[\](){}]+", " ", text).split())

    quality = QUALITY.search(text)
    head = text[: quality.start()] if quality else text
    episode = EPISODE.search(head)

    # The last plausible year wins; a leading one is part of the title ("1917").
    latest = datetime.date.today().year + 2
    years = [m for m in YEAR.finditer(head)
             if m.start() > 0 and int(m.group()) <= latest]
    year = years[-1] if years else None

    cuts = [m.start() for m in (year, episode) if m]
    title = head[: min(cuts)] if cuts else head
    titles = [t.strip(" -") for t in
              re.split(r"\b(?:aka|a k a)\b", title, flags=re.I)]

    def number(*groups):
        for group in groups:
            if episode and episode.group(group):
                return int(episode.group(group))
        return None

    return {
        "titles": [t for t in titles if t],
        "year": int(year.group()) if year else None,
        "season": number("s1", "s2", "s3"),
        "episode": number("e1", "e2"),
    }


def parse_filename(path):
    """Return {titles, year, season, episode} for a file or folder path.

    If the name itself has no title ("S01E02.mkv"), parent folders are used.
    """
    path = PurePath(path)
    info = _parse_name(path.name)
    for parent in list(path.parents)[:2]:
        if info["titles"] or not parent.name:
            break
        outer = _parse_name(parent.name)
        for key in ("titles", "year", "season"):
            info[key] = info[key] or outer[key]
    return info


# --- Searching --------------------------------------------------------------
@lru_cache(maxsize=2048)  # every episode of a series asks the same question
def suggest(query, timeout=15):
    """Raw results of the suggestion endpoint for one query."""
    response = requests.get(
        URL.format(query=quote(query.lower(), safe="")),
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=timeout,
    )
    if response.status_code == 404:
        return ()
    response.raise_for_status()
    return tuple(response.json().get("d", []))


def _normalize(title):
    title = unicodedata.normalize("NFKD", title.replace("&", " and "))
    title = "".join(c for c in title if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", title.casefold()).split())


def _score(item, info):
    name = _normalize(item.get("l", ""))
    similarity = max(
        SequenceMatcher(None, _normalize(t), name).ratio() for t in info["titles"]
    )
    year, found = info["year"], item.get("y")
    if year is None:
        year_points = 0.15
    elif found == year:
        year_points = 0.25
    elif found and abs(found - year) == 1:
        year_points = 0.15
    else:
        year_points = 0.0
    score = 0.75 * similarity + year_points
    if info["season"] is None and item.get("qid") in SERIES_TYPES:
        score -= 0.1  # a file with no season number is more likely a movie
    return round(score, 3)


def search(info, limit=5, min_score=MIN_SCORE):
    """Ranked matches for parsed file info, best first."""
    if not info["titles"]:
        return []
    allowed = SERIES_TYPES if info["season"] is not None else (
        MOVIE_TYPES | SERIES_TYPES)

    queries = []
    for title in info["titles"]:
        if info["year"]:
            queries.append(f"{title} {info['year']}")
        queries.append(title)

    matches = {}
    for query in queries:
        for item in suggest(query):
            if (not str(item.get("id", "")).startswith("tt")
                    or item.get("qid") not in allowed):
                continue
            matches[item["id"]] = {
                "id": item["id"],
                "title": item.get("l", ""),
                "type": item["qid"],
                "year": item.get("y"),
                "poster_url": (item.get("i") or {}).get("imageUrl", ""),
                "score": _score(item, info),
                "rank": item.get("rank") or 10**9,  # lower = more popular
            }
        if any(m["score"] >= 0.95 for m in matches.values()):
            break  # confident enough, no need for the fallback queries

    ranked = sorted(matches.values(), key=lambda m: (-m["score"], m["rank"]))
    return [m for m in ranked if m["score"] >= min_score][:limit]


def find(path, limit=1):
    """{"d": [{id, title, type, year}]} for a media file or folder name."""
    keys = ("id", "title", "type", "year")
    matches = search(parse_filename(path), limit)
    return {"d": [{k: m[k] for k in keys} for m in matches]}


def main():
    parser = argparse.ArgumentParser(description="Find the IMDb title of a file.")
    parser.add_argument("name", help="file name, folder name or path")
    parser.add_argument("--limit", type=int, default=1)
    args = parser.parse_args()
    try:
        result = find(args.name, args.limit)
    except (requests.RequestException, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
