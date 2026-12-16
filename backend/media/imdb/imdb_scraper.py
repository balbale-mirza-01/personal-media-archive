#!/usr/bin/env python3
"""Collect data for one IMDb title from the pages' __NEXT_DATA__ JSON.

Where each value lives is defined in imdb_data_map.json, not in this code.

    export IMDB_WAF_TOKEN='...'       # aws-waf-token cookie from your browser
    export IMDB_USER_AGENT='...'      # User-Agent of that same browser
    python imdb_scraper.py tt0944947 -o got.json
"""
import argparse
import getpass
import html
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import requests

DEFAULT_MAP = Path(__file__).with_name("imdb_data_map.json")
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:162.0) "
    "Gecko/20100101 Firefox/162.0"
)
SERIES_TYPES = {"tvSeries", "tvMiniSeries"}
NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)
DELAY_SECONDS = 1.5
log = logging.getLogger(__name__)
_last_request = 0.0  # shared, so bulk imports are paced too


class ScrapeError(Exception):
    """A page could not be fetched or parsed."""


class NotFoundError(ScrapeError):
    """The page does not exist (HTTP 404)."""


class BlockedError(ScrapeError):
    """AWS WAF rejected the token; further requests are pointless."""


# --- Fetching ---------------------------------------------------------------
class Client:
    def __init__(self, token, user_agent=DEFAULT_USER_AGENT, dump_dir=None):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        if token:
            self.session.cookies.set("aws-waf-token", token, domain=".imdb.com")
        self.dump_dir = Path(dump_dir) if dump_dir else None

    def next_data(self, url, label):
        """Return the parsed __NEXT_DATA__ of a page."""
        for attempt in (1, 2):
            global _last_request
            time.sleep(max(0.0, _last_request + DELAY_SECONDS - time.monotonic()))
            _last_request = time.monotonic()
            log.info("GET %s", url)
            try:
                response = self.session.get(url, timeout=20)
            except requests.RequestException as exc:
                if attempt == 2:
                    raise ScrapeError(f"Network error for {url}: {exc}") from exc
                continue
            if response.status_code < 500 or attempt == 2:
                break

        status = response.status_code
        if status in (202, 403, 429) or response.headers.get("x-amzn-waf-action"):
            raise BlockedError(
                f"Blocked (HTTP {status}) at {url}. Copy a fresh aws-waf-token "
                "and the matching User-Agent from your browser."
            )
        if status == 404:
            raise NotFoundError(f"HTTP 404 for {url}")
        if status != 200:
            raise ScrapeError(f"HTTP {status} for {url}")

        match = NEXT_DATA_RE.search(response.text)
        if not match:
            raise ScrapeError(f"No __NEXT_DATA__ in {url} (token expired?)")
        try:
            data = json.loads(match.group(1))
        except ValueError as exc:
            raise ScrapeError(f"Invalid __NEXT_DATA__ JSON in {url}") from exc

        if self.dump_dir:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            (self.dump_dir / f"{label}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return data


# --- Mapping ----------------------------------------------------------------
def lookup(data, path):
    """Follow a dotted path; "key[]" iterates over a list.

    Returns None if nothing is found, or a flat list if the path contains [].
    """
    values, is_list = [data], False
    for part in path.split("."):
        iterate = part.endswith("[]")
        key = part[:-2] if iterate else part
        found = []
        for value in values:
            value = value.get(key) if isinstance(value, dict) else None
            if value is None:
                continue
            if not iterate:
                found.append(value)
            elif isinstance(value, list):
                found.extend(item for item in value if item is not None)
        values, is_list = found, is_list or iterate
    if not values:
        return None
    return values if is_list else values[0]


def format_date(value):
    """{"year": 2011, "month": 4, "day": 17} -> "2011-04-17"."""
    if not isinstance(value, dict) or not value.get("year"):
        return None
    text = f"{value['year']:04d}"
    if value.get("month"):
        text += f"-{value['month']:02d}"
        if value.get("day"):
            text += f"-{value['day']:02d}"
    return text


def extract(data, fields, warnings, prefix=""):
    """Build a result dict from `data` according to the map's `fields`."""
    result = {}
    for name, spec in fields.items():
        if isinstance(spec, list):  # short form: just the fallback paths
            spec = {"paths": spec}
        value = None
        for path in spec["paths"]:  # first path that yields a value wins
            value = lookup(data, path)
            if value not in (None, "", []):
                break
        if spec.get("type") == "date":
            value = format_date(value)

        if value in (None, "", []):
            value = None
            if not spec.get("optional"):
                message = f"Not found: {prefix}{name}"
                if message not in warnings:
                    warnings.append(message)
        else:
            if spec.get("limit"):
                value = value[: spec["limit"]]
            if "fields" in spec:
                items = value if isinstance(value, list) else [value]
                value = [
                    extract(item, spec["fields"], warnings, f"{prefix}{name}.")
                    for item in items
                ]
            elif isinstance(value, str):
                value = html.unescape(value)
        result[name] = value
    return result


# --- Scraping ---------------------------------------------------------------
def scrape_page(client, data_map, page, imdb_id, warnings, season=""):
    config = data_map[page]
    url = config["url"].format(imdb_id=imdb_id, season=season)
    label = f"{page}_{season}" if season else page
    return extract(client.next_data(url, label), config["fields"], warnings)


def scrape_seasons(client, data_map, imdb_id, season_numbers, warnings):
    """Fetch one episodes page per season."""
    first_page = None
    if not season_numbers:  # title page had no list: ask the episodes page
        first_page = scrape_page(client, data_map, "episodes", imdb_id, warnings)
        season_numbers = first_page["season_numbers"]
    if not season_numbers:
        warnings.append("No season list found")
        return []

    seasons = []
    for number in dict.fromkeys(str(n) for n in season_numbers):
        page = scrape_page(
            client, data_map, "episodes", imdb_id, warnings, season=number
        )
        episodes = page["episodes"] or []
        other = {str(e["season"]) for e in episodes if e["season"] is not None}
        if other - {number}:
            warnings.append(f"Season {number} page returned season(s) {sorted(other)}")
        for episode in episodes:
            del episode["season"]
        seasons.append({
            "season": number,
            "episode_count": len(episodes),
            "episodes": episodes,
        })
    return seasons


def scrape(imdb_id, client, data_map, with_episodes=True):
    """Return everything about one title. Raises ScrapeError if it can't start."""
    if not re.fullmatch(r"tt\d{7,10}", imdb_id):
        raise ScrapeError(f"Invalid IMDb title id: {imdb_id!r}")

    warnings = []
    result = {"imdb_id": imdb_id}
    result.update(scrape_page(client, data_map, "title", imdb_id, warnings))
    season_numbers = result.pop("season_numbers")
    listed_total = result.pop("episode_count")
    # Keep the season list even when no episode pages are fetched.
    if result["type"] in SERIES_TYPES:
        result["season_numbers"] = [str(n) for n in dict.fromkeys(season_numbers or [])]
        result["season_count"] = sum(n.isdigit() for n in result["season_numbers"])
        result["episode_count"] = listed_total

    # The other pages are extras: keep what we have if one of them fails.
    try:
        result["parental_guide"] = None
        guide = scrape_page(client, data_map, "parental_guide", imdb_id, warnings)
        result["parental_guide"] = guide["categories"]

        if result["type"] in SERIES_TYPES and with_episodes:
            seasons = scrape_seasons(
                client, data_map, imdb_id, season_numbers, warnings
            )
            counted = sum(s["episode_count"] for s in seasons)
            result["season_count"] = sum(s["season"].isdigit() for s in seasons)
            result["episode_count"] = listed_total or counted
            result["seasons"] = seasons
            if listed_total and counted != listed_total:
                warnings.append(
                    f"IMDb lists {listed_total} episodes but {counted} were "
                    "collected (a long season may be cut off at its first page)"
                )
    except ScrapeError as exc:
        warnings.append(f"Incomplete result: {exc}")
        if isinstance(exc, BlockedError):
            result["blocked"] = True  # callers should stop sending requests

    result["warnings"] = warnings
    return result


def main():
    parser = argparse.ArgumentParser(description="Scrape one IMDb title to JSON.")
    parser.add_argument("imdb_id", help="for example tt0944947")
    parser.add_argument("--token", default=os.getenv("IMDB_WAF_TOKEN"),
                        help="aws-waf-token (default: $IMDB_WAF_TOKEN or a prompt)")
    parser.add_argument("--user-agent",
                        default=os.getenv("IMDB_USER_AGENT") or DEFAULT_USER_AGENT)
    parser.add_argument("--map", default=DEFAULT_MAP, type=Path)
    parser.add_argument("-o", "--output", type=Path, help="default: stdout")
    parser.add_argument("--no-episodes", action="store_true",
                        help="skip the per-season requests")
    parser.add_argument("--dump", metavar="DIR",
                        help="save each page's raw JSON, to fix paths in the map")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    token = args.token
    if token is None and sys.stdin.isatty():
        token = getpass.getpass("aws-waf-token (hidden): ")
    # Accept "aws-waf-token=..." or a longer cookie string too.
    token = (token or "").strip().strip('"')
    found = re.search(r"aws-waf-token=([^;]+)", token)
    token = found.group(1) if found else token

    try:
        data_map = json.loads(args.map.read_text(encoding="utf-8"))
        client = Client(token, args.user_agent, args.dump)
        result = scrape(args.imdb_id, client, data_map, not args.no_episodes)
    except (ScrapeError, OSError, ValueError, KeyError) as exc:
        print(f"Error: {exc!r}", file=sys.stderr)
        return 1

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    for warning in result["warnings"]:
        print(f"Warning: {warning}", file=sys.stderr)
    return 2 if any(w.startswith("Incomplete") for w in result["warnings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
