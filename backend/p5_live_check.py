"""P5 live check. Run from the backend folder with the server running.

    python p5_live_check.py tt0944947 1

Arguments: the IMDb id of a series that is already in your archive, and the
season number to fetch. It logs in as the demo admin (password demo1234),
never reads or prints the aws-waf-token (the server already holds it), and
prints only counts.
"""
import sys

import requests

BASE = "http://localhost:8000/api"


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    imdb_id, season_number = sys.argv[1], int(sys.argv[2])

    login = requests.post(f"{BASE}/auth/token/",
                          json={"username": "admin", "password": "demo1234"})
    login.raise_for_status()
    http = requests.Session()
    http.headers["Authorization"] = f"Token {login.json()['token']}"

    found = http.get(f"{BASE}/media-items/", params={"search": imdb_id}).json()["results"]
    if not found:
        sys.exit(f"{imdb_id} is not in the archive. Import it first.")
    item = found[0]
    print(f"Series: {item['title_en']} (id {item['id']}), "
          f"IMDb rating {item['imdb_rating']}, status {item['watch_status']}")

    reply = http.post(f"{BASE}/media-items/{item['id']}/refresh-seasons/")
    print("refresh-seasons:", reply.status_code)
    if reply.status_code == 200:
        data = reply.json()
        print("  new seasons:", data["created"],
              "| episodes_total:", data["series"]["episodes_total"],
              "| warnings:", data["warnings"])
        seasons = {s["season_number"]: s for s in data["series"]["seasons"]}
    else:
        print("  ", reply.json())
        seasons = {s["season_number"]: s for s in item["seasons"]}

    season = seasons.get(season_number)
    if not season:
        sys.exit(f"The archive has no season {season_number} for this series.")

    for attempt in (1, 2):
        reply = http.post(f"{BASE}/seasons/{season['id']}/fetch-episodes/")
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
        print("  synced at:", loaded["episodes_synced_at"],
              "| series:", data["series"])
        for warning in data["warnings"]:
            print("  warning:", warning)


main()
