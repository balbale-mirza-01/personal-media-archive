"""Django-facing API. Keeps the function names and dict shapes of the old module.

Optional settings: IMDB_WAF_TOKEN, IMDB_USER_AGENT, IMDB_DATA_MAP.
"""
import json
import logging
import os
import re
from pathlib import Path

import requests
from django.conf import settings
from django.core.cache import cache

from . import imdb_find, imdb_scraper

log = logging.getLogger(__name__)

ImdbScrapeError = imdb_scraper.ScrapeError
ImdbNotFoundError = imdb_scraper.NotFoundError
ImdbBlockedError = imdb_scraper.BlockedError

CACHE_KEY = "imdb:credentials"
PG_KEYS = {
    "nudity": ("sex_nudity", "Sex & Nudity"),
    "violence": ("violence_gore", "Violence & Gore"),
    "profanity": ("profanity", "Profanity"),
    "alcohol": ("alcohol_drugs", "Alcohol, Drugs & Smoking"),
    "frightening": ("frightening_intense", "Frightening & Intense Scenes"),
}
SEVERITY = {"none": 0, "mild": 3, "moderate": 6, "severe": 9}
EVIDENCE_LIMIT = 10


# --- Credentials ------------------------------------------------------------
def set_request_credentials(aws_waf_token=None, user_agent=None):
    """None leaves a value untouched; an empty string removes it."""
    creds = dict(cache.get(CACHE_KEY) or {})
    if aws_waf_token is not None:
        token = str(aws_waf_token).strip().strip('"')
        found = re.search(r"aws-waf-token=([^;]+)", token)
        creds["aws_waf_token"] = found.group(1) if found else token
    if user_agent is not None:
        creds["user_agent"] = str(user_agent).strip()
    creds = {k: v for k, v in creds.items() if v}
    cache.set(CACHE_KEY, creds, timeout=None)
    return creds


def get_request_credentials():
    return dict(cache.get(CACHE_KEY) or {})


def clear_request_credentials():
    cache.delete(CACHE_KEY)


def _setting(name):
    return getattr(settings, name, None) or os.getenv(name)


def credentials_source():
    if get_request_credentials():
        return "manual"
    if _setting("IMDB_WAF_TOKEN") or _setting("IMDB_USER_AGENT"):
        return "env"
    return "default"


def _client():
    creds = get_request_credentials()
    return imdb_scraper.Client(
        creds.get("aws_waf_token") or _setting("IMDB_WAF_TOKEN"),
        creds.get("user_agent") or _setting("IMDB_USER_AGENT")
        or imdb_scraper.DEFAULT_USER_AGENT,
    )


def _data_map():
    # Read on every call, so edits to the map apply without a restart.
    path = Path(_setting("IMDB_DATA_MAP") or imdb_scraper.DEFAULT_MAP)
    return json.loads(path.read_text(encoding="utf-8"))


# --- Converting to the old shapes -------------------------------------------
def _person(entry):
    name = entry.get("name") or ""
    first, _, last = name.partition(" ")
    return {
        "nm": entry.get("id") or "", "name": name,
        "first_name": first, "last_name": last,
        "characters": entry.get("characters") or [],
    }


def _credits(raw, role):
    return [
        _person(p)
        for group in raw.get("principal_credits") or []
        if (group.get("role") or "").lower().startswith(role)
        for p in group.get("people") or []
        if p.get("id")
    ]


def _parental_guide(categories):
    result = {}
    for item in categories or []:
        known = PG_KEYS.get(str(item.get("id")).lower())
        if not known:
            continue
        key, label = known
        severity = (item.get("severity") or "None").title()
        severity_key = next(
            (k for k in SEVERITY if severity.lower().startswith(k)), "none")
        comments = [c for c in item.get("comments") or [] if c.get("text")]
        for comment in comments:
            comment["spoiler"] = bool(comment.get("spoiler"))
        # Plain-text fields carry no spoiler flag, so spoilers stay out of them.
        safe = [c["text"] for c in comments if not c["spoiler"]]
        result[key] = {
            "label": item.get("name") or label,
            "severity": severity,
            "severity_key": severity_key,
            "score": SEVERITY[severity_key],
            "summary": " ".join(safe)[:500],
            "evidence": safe[:EVIDENCE_LIMIT],
            "comments": comments,  # every comment on the page: [{text, spoiler}]
            # The page only counts spoiler comments; it does not include them.
            "spoiler_count": item.get("spoiler_count") or 0,
        }
    return {"categories": result}


def _name_key(name):
    return " ".join(str(name or "").replace("\u2019", "'").casefold().split())


def _genres(raw, franchise_names):
    """Split IMDb genres and interests into (genres, franchises).

    Franchise interests ("The Matrix") become tags later, not sub-genres.
    An interest named like a main genre only supplies that genre's IMDb id.
    """
    genres = [{"name": g, "imdb_genre_id": None, "genre_type": "main"}
              for g in raw.get("genres") or []]
    known = {_name_key(g["name"]): g for g in genres}
    franchise_keys = {_name_key(n) for n in franchise_names}
    franchises = {}
    for interest in raw.get("interests") or []:
        name = interest.get("name")
        key = _name_key(name)
        if not key:
            continue
        interest_id = interest.get("id") or None
        if key in franchise_keys:
            franchises.setdefault(
                key, {"name": name, "imdb_interest_id": interest_id})
        elif key in known:
            if known[key]["genre_type"] == "main":
                known[key]["imdb_genre_id"] = interest_id
        else:
            known[key] = {"name": name, "imdb_genre_id": interest_id,
                          "genre_type": "sub"}
            genres.append(known[key])
    return genres, list(franchises.values())


def _interest_names(raw, franchise_names):
    """Interest names in IMDb's order, without franchises."""
    skip = {_name_key(n) for n in franchise_names}
    names = {}
    for interest in raw.get("interests") or []:
        key = _name_key(interest.get("name"))
        if key and key not in skip:
            names.setdefault(key, interest["name"])
    return list(names.values())


def _details(raw, franchise_names=()):
    genres, franchises = _genres(raw, franchise_names)
    seconds = raw.get("runtime_seconds")
    aspect = raw.get("aspect_ratio") or []
    return {
        "imdb_id": raw["imdb_id"],
        "title": raw.get("title") or "",
        "title_original": raw.get("original_title") or "",
        "year": raw.get("release_year"),
        "end_year": raw.get("end_year"),
        "type": "series" if raw.get("type") in imdb_scraper.SERIES_TYPES else "movie",
        "mpa_rating": raw.get("certificate") or "",
        "runtime_minutes": seconds // 60 if seconds else None,
        "genres": genres,
        "interests": _interest_names(raw, franchise_names),
        "franchises": franchises,
        "imdb_rating": raw.get("user_rating"),
        "imdb_votes": raw.get("vote_count"),
        "synopsis": raw.get("plot") or "",
        "poster_url": raw.get("poster_url") or "",
        "languages": raw.get("languages") or [],
        "countries": raw.get("countries") or [],
        "aspect_ratio": aspect[0] if aspect else "",
        "directors": _credits(raw, "director")[:10],
        "creators": _credits(raw, "creator")[:5],
        "writers": _credits(raw, "writer")[:10],
        "stars": [_person(p) for p in raw.get("top_cast") or [] if p.get("id")],
        "parents_guide": _parental_guide(raw.get("parental_guide")),
        "season_numbers": raw.get("season_numbers") or [],
        "season_count": raw.get("season_count"),
        "episode_count": raw.get("episode_count"),
        "seasons": raw.get("seasons") or [],
        "warnings": raw.get("warnings") or [],
        "blocked": bool(raw.get("blocked")),
        "source": "next_data_scrape",
    }


# --- Public API -------------------------------------------------------------
def scrape_title_details(imdb_id, with_episodes=True):
    """Full details of one title, or None if it does not exist."""
    data_map = _data_map()
    try:
        raw = imdb_scraper.scrape(
            (imdb_id or "").strip(), _client(), data_map, with_episodes)
    except imdb_scraper.NotFoundError:
        return None
    for warning in raw["warnings"]:
        log.warning("%s: %s", imdb_id, warning)
    return _details(raw, data_map.get("franchise_interests") or ())


def _title_id(imdb_id):
    imdb_id = (imdb_id or "").strip()
    if not re.fullmatch(r"tt\d{7,10}", imdb_id):
        raise ImdbScrapeError(f"Invalid IMDb title id: {imdb_id!r}")
    return imdb_id


def scrape_season_list(imdb_id):
    """{"season_numbers": [str], "episode_total": int|None, "warnings": []}."""
    imdb_id = _title_id(imdb_id)
    client, data_map = _client(), _data_map()
    title_warnings, warnings = [], []
    page = imdb_scraper.scrape_page(
        client, data_map, "title", imdb_id, title_warnings)
    numbers = page["season_numbers"]
    if not numbers:  # title page had no list: ask the episodes page
        numbers = imdb_scraper.scrape_page(
            client, data_map, "episodes", imdb_id, warnings)["season_numbers"]
    if not numbers:
        warnings.append("No season list found")
    return {
        "season_numbers": [str(n) for n in dict.fromkeys(numbers or [])],
        "episode_total": page["episode_count"],
        "warnings": warnings,
    }


def _int_or_none(value):
    text = str(value).strip()
    return int(text) if text.isdecimal() else None


def scrape_season_episodes(imdb_id, season_number):
    """Episodes of one season, from a single request."""
    imdb_id = _title_id(imdb_id)
    season = str(season_number).strip()
    if not re.fullmatch(r"\d{1,4}|unknown", season):
        raise ImdbScrapeError(f"Invalid season number: {season_number!r}")

    warnings = []
    page = imdb_scraper.scrape_page(
        _client(), _data_map(), "episodes", imdb_id, warnings, season=season)
    rows = page["episodes"] or []
    other = {str(e["season"]) for e in rows if e["season"] is not None} - {season}
    if other:  # IMDb answered with a different season: do not store it
        raise ImdbScrapeError(
            f"Asked for season {season} but the page returned {sorted(other)}")
    if page.get("has_next_page"):
        warnings.append(
            f"Season {season} is cut off at its first page ({len(rows)} episodes)")
    return {
        "season": season,
        "episodes": [{
            "number": _int_or_none(e["number"]),
            "id": e["id"],
            "title": e["title"],
            "release_date": e["release_date"],
            "rating": e["rating"],
            "votes": e["votes"],
        } for e in rows],
        "warnings": warnings,
    }


def lookup_title(imdb_id):
    """Title, year and type from the title page only (one request), or None."""
    imdb_id = _title_id(imdb_id)
    try:
        page = imdb_scraper.scrape_page(
            _client(), _data_map(), "title", imdb_id, [])
    except imdb_scraper.NotFoundError:
        return None
    if not page["title"]:
        raise ImdbScrapeError(
            "The page loaded but no title was found; check imdb_data_map.json")
    return {
        "title": page["title"],
        "year": page["release_year"],
        "media_type": "series" if page["type"] in imdb_scraper.SERIES_TYPES else "movie",
    }


def check_connection(imdb_id="tt0111161"):
    """Fetch one title page to prove the token and User-Agent work."""
    info = lookup_title(imdb_id)
    if info is None:
        raise ImdbNotFoundError(f"No IMDb title {imdb_id}")
    return {"ok": True, "title": info["title"], "source": credentials_source()}


def credentials_status():
    """What is configured. Never contains the token itself."""
    creds = get_request_credentials()
    token = creds.get("aws_waf_token") or _setting("IMDB_WAF_TOKEN") or ""
    return {
        "has_token": bool(token),
        "token_length": len(token),
        "user_agent": creds.get("user_agent") or _setting("IMDB_USER_AGENT")
        or imdb_scraper.DEFAULT_USER_AGENT,
        "source": credentials_source(),
    }


def scrape_parental_guide(imdb_id):
    warnings = []
    guide = imdb_scraper.scrape_page(
        _client(), _data_map(), "parental_guide", imdb_id, warnings)
    return _parental_guide(guide["categories"])


def _candidate(match):
    return {
        "imdb_id": match["id"],
        "title": match["title"],
        "year": match["year"],
        "media_type": "series" if match["type"] in imdb_find.SERIES_TYPES else "movie",
        "poster_url": match["poster_url"],
        "approx_match_score": min(match["score"], 1.0),
    }


def _search(info, limit):
    try:
        return [_candidate(m) for m in imdb_find.search(info, limit)]
    except (requests.RequestException, ValueError) as exc:
        raise ImdbScrapeError(f"Title search failed: {exc}") from exc


def scrape_find(query, year=None, media_type=None, limit=10):
    """Search by title. media_type is "movie", "series" or None."""
    query = (query or "").strip()
    info = {
        "titles": [query] if query else [],
        "year": int(year) if year else None,
        "season": 1 if media_type == "series" else None,
        "episode": None,
    }
    rows = _search(info, limit)
    return [r for r in rows if not media_type or r["media_type"] == media_type]


def match_media_file(path, limit=5):
    """Parsed file name plus candidates, for the drive scanner."""
    info = imdb_find.parse_filename(path)
    return {"parsed": info, "candidates": _search(info, limit)}
