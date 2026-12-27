# Media KArchive Management System

A personal media archive: a React + Vite + Tailwind frontend and a Django REST
Framework backend (SQLite). It catalogs movies and series, links them to files
on your hard drives, and fills in details from IMDb. It runs locally.

See `.docs/library-guide.md` for how to use the Library page, `.docs/PRD.md` for
the product description and `.docs/imdb-and-offline.md` for how the IMDb
connection and the offline copy work.

## Requirements

- Node.js 20+ and pnpm 10+
- Python 3.12+ (developed on 3.15) with the packages in `backend/requirements.txt`

## Getting started (Windows CMD)

Backend:

```
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 8000 --noreload
```

`seed_demo` creates the demo users `admin` and `user` (password `demo1234`).

Frontend (second window, project root):

```
pnpm install
pnpm dev          # Vite dev server on http://localhost:5173, /api proxied to :8000
pnpm build        # production build into dist
pnpm preview      # serve the production build
pnpm lint
```

Run the tests (backend folder, venv active): `python manage.py test media`

## Library page

Connect a hard drive, scan its `Movies` and `Series` folders, match them to
IMDb, then optionally rename and merge the folders. Renaming is the only step
that changes the disk, and each batch can be undone. See
`.docs/library-guide.md`.

## IMDb connection

Scraping IMDb needs an `aws-waf-token` cookie and the matching User-Agent from
your browser. Enter them in **Settings, IMDb connection** (or in the panel on
the Scan page) and press Test. They are kept in a local file cache on the
server (`backend/.cache`, not committed) and the API never returns the token.
As an alternative, set `IMDB_WAF_TOKEN` and `IMDB_USER_AGENT` before starting
the backend. Title search needs no token.

## Offline copy

Every time the app loads from the backend it stores a read-only copy of the
archive in the browser (IndexedDB). If the backend is down, signing in opens
that copy: you can browse, search and filter, but every write control is
disabled. The app reconnects by itself when the backend returns. Manage the
copy in **Settings, Offline copy**. For the app to open while Django is
stopped, serve the production build (`pnpm build`, then `pnpm preview`).

## Demo authentication

The login page offers two demo accounts (admin, user). Signing in requests a
DRF token from the backend; the token is stored in `localStorage` and the demo
user under `mkbs_demo_user`.

## Project layout

```
src/
  pages/        # Route pages (Home, Catalog, Scan, Genres, Persons, Settings, ...)
  components/   # Feature components + shadcn/ui primitives
  lib/          # Store (API and offline modes), offline store, auth, theme
  api/          # REST client, endpoints, mappers
backend/
  config/       # Django settings and URLs
  media/        # Models, API views, ingest, scanner
  media/imdb/   # IMDb scraper, adapter and the editable data map
```
