#!/usr/bin/env python
"""Manual live-check harness for the IMDb pipeline. Not part of the test suite.

Run from the backend folder (virtual environment active):

    python scripts_manual_test.py parse                       # filename parser, no network
    python scripts_manual_test.py find "the matrix" 1999      # title search (no token needed)
    python scripts_manual_test.py scrape tt0133093            # one title (needs the token)
    python scripts_manual_test.py match tt0133093 "The.Matrix.1999.1080p.mkv"
    python scripts_manual_test.py ingest tt0133093            # database round trip, rolled back
    python scripts_manual_test.py season tt0944947 1          # needs `runserver` running

`scrape`, `match` and `ingest` use the saved IMDb credentials (the Settings
page stores them in the Django cache) or the IMDB_WAF_TOKEN and
IMDB_USER_AGENT environment variables. The token is never printed.
`season` talks to the running server as the demo admin and prints counts only.
"""
import json
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def show(obj):
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def setup():
    import django
    django.setup()


def cmd_parse(lines):
    from media.filename_parser import normalize_imdb_id, parse_query_line
    for line in lines or ["tt0133093",
                          "https://www.imdb.com/title/tt0133093/",
                          "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv",
                          "Breaking.Bad.S01E03.720p.WEB-DL.mp4",
                          "Dune (2021) [2160p WEB-DL] CD1.mp4"]:
        print(f"\nLINE: {line!r}")
        show(parse_query_line(line))
        print("normalize_imdb_id ->", normalize_imdb_id(line))


def cmd_find(query, year=None):
    from media.imdb_client import search_titles
    show(search_titles(query, int(year) if year else None))


def cmd_scrape(imdb_id):
    from media.imdb_client import get_title_details
    details = get_title_details(imdb_id)
    if details is None:
        print("IMDb has no title", imdb_id)
        return
    show({k: v for k, v in details.items()
          if k not in ("stars", "creators", "directors", "genres", "parents_guide")})
    print("stars:", [p["name"] for p in details["stars"]][:8])
    print("genres:", [g["name"] for g in details["genres"]])
    print("franchises:", [f["name"] for f in details["franchises"]])
    show(details["parents_guide"])


def cmd_match(lines):
    from media.bulk_match import bulk_match_lines
    rows, summary = bulk_match_lines(lines or [
        "tt0133093",
        "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv",
        "some totally unmatched gibberish zzz",
    ], delay_ms=300)
    for r in rows:
        print("\nROW:", r["query"], "->", r["status"],
              r.get("imdb_id"), r.get("match_title"),
              f"conf={r.get('confidence')}")
        for c in r.get("candidates", [])[:3]:
            print("   cand:", c["imdb_id"], c["title"], c.get("year"))
    print("\nSUMMARY:", summary)


def cmd_ingest(imdb_id):
    """Full database round trip through the ingest service; nothing is saved."""
    from django.db import transaction
    from media.ingest import ingest_selections
    from media.models import MediaItem
    with transaction.atomic():
        results = ingest_selections([{"imdb_id": imdb_id, "kind": "movie"}])
        show(results)
        item = MediaItem.objects.filter(imdb_id=imdb_id).first()
        if item:
            print("DB row:", item, "| rating:", item.imdb_rating,
                  "| genres:", list(item.genres.values_list("name", flat=True)),
                  "| credits:", item.credits.count(),
                  "| tags:", list(item.tags.values_list("name", flat=True)))
        transaction.set_rollback(True)


def cmd_season(imdb_id, season_number, base="http://localhost:8000/api"):
    """Fetch one season of a series that is already in the archive, twice."""
    import requests
    season_number = int(season_number)
    login = requests.post(f"{base}/auth/token/",
                          json={"username": "admin", "password": "demo1234"})
    login.raise_for_status()
    http = requests.Session()
    http.headers["Authorization"] = f"Token {login.json()['token']}"

    found = http.get(f"{base}/media-items/", params={"search": imdb_id}).json()["results"]
    if not found:
        sys.exit(f"{imdb_id} is not in the archive. Import it first.")
    item = found[0]
    print(f"Series: {item['title_en']} (id {item['id']}), "
          f"IMDb rating {item['imdb_rating']}, status {item['watch_status']}")

    reply = http.post(f"{base}/media-items/{item['id']}/refresh-seasons/")
    print("refresh-seasons:", reply.status_code)
    if reply.status_code == 200:
        data = reply.json()
        print("  new seasons:", data["created"], "| warnings:", data["warnings"])
        seasons = {s["season_number"]: s for s in data["series"]["seasons"]}
    else:
        print("  ", reply.json())
        seasons = {s["season_number"]: s for s in item["seasons"]}

    season = seasons.get(season_number)
    if not season:
        sys.exit(f"The archive has no season {season_number} for this series.")
    for attempt in (1, 2):
        reply = http.post(f"{base}/seasons/{season['id']}/fetch-episodes/")
        print(f"fetch-episodes #{attempt}:", reply.status_code)
        data = reply.json()
        if reply.status_code != 200:
            print("  ", data)
            return
        loaded = data["season"]
        numbers = [e["episode_number"] for e in loaded["episodes"]]
        print("  created:", data["created"], "updated:", data["updated"],
              "| listed:", len(numbers), f"(first number {min(numbers, default=None)})",
              "| counted:", loaded["episode_count"],
              "| watched:", loaded["watched_count"])
        print("  synced at:", loaded["episodes_synced_at"], "| series:", data["series"])
        for warning in data["warnings"]:
            print("  warning:", warning)


COMMANDS = {
    "parse": (False, lambda a: cmd_parse(a)),
    "find": (True, lambda a: cmd_find(a[0], a[1] if len(a) > 1 else None)),
    "scrape": (True, lambda a: cmd_scrape(a[0])),
    "match": (True, lambda a: cmd_match(a)),
    "ingest": (True, lambda a: cmd_ingest(a[0])),
    "season": (False, lambda a: cmd_season(a[0], a[1])),
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    needs_django, run = COMMANDS[sys.argv[1]]
    setup()
    run(sys.argv[2:])
