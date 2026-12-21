# IMDb scraper and offline copy (phases P1 to P9)

## IMDb scraper (`backend/media/imdb/`)

- `imdb_scraper.py` fetches a page, reads the `__NEXT_DATA__` JSON and maps it
  with `imdb_data_map.json`. Requests are paced at 1.5 seconds. A 202, 403 or
  429 answer means IMDb blocked the request (`BlockedError`).
- `adapter.py` turns pages into the shapes the app needs: title details, parental
  guide, season list, season episodes, search candidates, connection test.
- `imdb_find.py` parses file names and searches IMDb's public suggestion
  endpoint (no token).
- `media/imdb_client.py` is the thin doorway used by views, bulk match and ingest.
- Credentials (`aws-waf-token`, User-Agent) live in the Django cache
  (`backend/.cache`), with the environment variables `IMDB_WAF_TOKEN` and
  `IMDB_USER_AGENT` as fallback. The token is never returned by the API.
- If IMDb changes its pages, edit paths in `imdb_data_map.json` (or point
  `IMDB_DATA_MAP` at another file). `Not found:` warnings name the broken field.
  To refresh the real-page test fixtures, dump pages with
  `python media/imdb/imdb_scraper.py <id> --dump dumps` and run
  `python media/fixtures_imdb/build_real_fixtures.py dumps`.

Request cost: add a title 2 requests; fetch one season 1; refresh season list 1.

## Series

Adding a series creates empty season placeholders from IMDb's season list.
Episodes are loaded on demand from the series page (per season, or Fetch all
seasons, driven by the browser one season at a time). IMDb's un-aired "episode
0" (for example Game of Thrones season 1) is kept, labelled, and left out of
counts, progress and rating averages. Fetching again never changes watch status,
ratings or file links; the series IMDb rating is never overwritten by episodes.

## API additions

`GET /api/snapshot/`, `GET/PUT/DELETE /api/imdb/credentials/`,
`POST /api/imdb/test/`, `POST /api/media-items/{id}/refresh-seasons/`,
`POST /api/seasons/{id}/fetch-episodes/`. List endpoints accept `page_size`
(max 1000). IMDb errors return `{error, code}` with 503 `imdb_blocked`,
404 `imdb_not_found`, 502 `imdb_error`.

## Offline copy

`StoreContext` has one loader: backend snapshot (mode `api`, copy saved to
IndexedDB database `mkbs_offline`) or the stored copy (mode `offline`,
read-only). The copy is refreshed about 3 seconds after a write and every 10
minutes. While offline the app checks for the backend every 30 seconds and
switches back by itself. A rejected token triggers one silent demo re-login.

## Known limits and ideas

- The parental-guide page gives at most about 10 non-spoiler comments per category.
- A season longer than one episodes page may be cut off (the scraper warns).
- Poster images load from IMDb, so they need internet even when the backend is down.
- Later: link each physical file to its season and episode and show which
  episodes are available; fill the Scan activity log step by step during a batch match.
