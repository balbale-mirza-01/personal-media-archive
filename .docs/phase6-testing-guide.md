# Testing guide: scanner, IMDb and ingest

Commands are for Windows CMD with the backend virtual environment active.

## A. Automated tests (fastest)

```
cd backend
python manage.py test media
```

No network and no IMDb token are needed: tests use a made-up IMDb and a few
trimmed real IMDb pages (`media/fixtures_imdb/real/`). Expect every test OK.

## B. CLI scanner

```
mkdir C:\demo_drive\movies
mkdir "C:\demo_drive\series\Breaking Bad\Season 01"
type nul > "C:\demo_drive\movies\The.Matrix.1999.1080p.BluRay.x264-NTb.mkv"
type nul > "C:\demo_drive\movies\Inception.2010.2160p.WEB-DL.mp4"
type nul > "C:\demo_drive\series\Breaking Bad\Season 01\Breaking.Bad.S01E01.1080p.mkv"

python manage.py scan --path C:\demo_drive --dry-run
python manage.py scan --path C:\demo_drive --auto-match
```

`--dry-run` only reports. `--auto-match` ingests exact matches and needs the
IMDb token (see below). Check the rows: MediaItem, Person, Credit, Genre, Season
(series get empty season placeholders), MediaFile.

## C. Live checks against IMDb (needs the token)

Save the token and User-Agent in the app (Settings, IMDb connection) or set
`IMDB_WAF_TOKEN` and `IMDB_USER_AGENT`. Then, in `backend`:

```
python scripts_manual_test.py parse
python scripts_manual_test.py find "the matrix" 1999
python scripts_manual_test.py scrape tt0133093
python scripts_manual_test.py match tt0133093 "The.Matrix.1999.1080p.mkv"
python scripts_manual_test.py ingest tt0133093
```

`ingest` writes to a transaction that is rolled back. With the server running
and a series already in the archive:

```
python scripts_manual_test.py season tt0944947 1
```

It refreshes the season list and fetches season 1 twice; the second run must
create nothing. The scripts never print the token.

## D. In the browser

Backend and frontend running, token saved:

1. Settings, IMDb connection, Test connection succeeds.
2. Scan: paste a movie file name, a series file name and a bare `tt` id; confirm and import.
3. Series page: Fetch episodes for season 1, tick two episodes, fetch again: ticks and files are kept.
4. Fetch all seasons: progress advances; Cancel works.
5. Stop Django and reload: the amber "Offline copy, read-only" banner appears and every write control is disabled. Start Django: it reconnects within about 30 seconds.

## E. HTTP endpoints

```
curl -s -X POST http://127.0.0.1:8000/api/auth/token/ -H "Content-Type: application/json" -d "{\"username\":\"admin\",\"password\":\"demo1234\"}"
curl -s "http://127.0.0.1:8000/api/imdb/search/?q=matrix&year=1999" -H "Authorization: Token <token from the call above>"
```

Every endpoint except `/api/health/` and `/api/auth/token/` answers 401 without a token.
