# Repository notes

Self-hosted React + Vite + Tailwind frontend and Django REST backend for the
Media KArchive Management System. No hosted-platform SDKs, analytics plugins
or branding; the project must remain fully self-hostable.

- Package manager: pnpm (keep `pnpm-lock.yaml`; do not add `package-lock.json`).
  Windows CMD commands in docs.
- `src/lib/StoreContext.jsx`: the data layer. Mode `api` reads and writes the
  Django API; mode `offline` is a read-only copy kept in IndexedDB
  (`src/lib/offlineStore.js`). Every mutator calls `assertWritable()`; write
  controls use `useReadOnly()` from `src/lib/useReadOnly.js`.
- `src/lib/store.js`: pure helpers and the legacy localStorage store (only
  reachable through `importData`; to be removed later).
- `src/lib/AuthContext.jsx` + `src/lib/demoAuth.js`: demo login that obtains a
  DRF token.
- `backend/media/imdb/`: the IMDb scraper. `imdb_data_map.json` holds every
  field path (edit it when IMDb changes its pages); `adapter.py` is the only
  entry point the rest of the app uses (through `media/imdb_client.py`).
- Never put, log, return or commit the IMDb `aws-waf-token`.
- Tests: `python manage.py test media` in `backend/` (no network, no token).
