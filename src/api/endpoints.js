// REST endpoint wrappers for the Django/DRF backend (Phase 7).
// All functions return API-shaped JSON; field mapping happens in mappers.js.

import { api, unwrapList, listAll, getToken, setToken } from "./client";

export { getToken, setToken };

// ---------- Auth ----------
export const authApi = {
  // Demo credentials accepted by the seeded backend users (admin / user).
  token: (username, password) =>
    api.post("/auth/token/", { username, password }),
};

// ---------- Collections ----------
const qs = (params) => {
  const p = Object.entries(params || {}).filter(
    ([, v]) => v !== undefined && v !== null && v !== "",
  );
  return p.length ? `?${new URLSearchParams(p).toString()}` : "";
};

export const mediaApi = {
  list: (params) => listAll("/media-items/", params),
  get: (id) => api.get(`/media-items/${id}/`),
  create: (payload) => api.post("/media-items/", payload),
  update: (id, payload) => api.put(`/media-items/${id}/`, payload),
  patch: (id, payload) => api.patch(`/media-items/${id}/`, payload),
  remove: (id) => api.del(`/media-items/${id}/`),
  bulkDelete: (ids) => api.post("/media-items/bulk-delete/", { ids }),
  bulkAddGenres: (ids, genre_ids) =>
    api.post("/media-items/bulk-add-genres/", { ids, genre_ids }),
  bulkAddTags: (ids, tag_ids) =>
    api.post("/media-items/bulk-add-tags/", { ids, tag_ids }),
  planMove: (ids, hard_drive_id) =>
    api.post("/media-items/plan-move/", { ids, hard_drive_id }),
  markFiles: (file_ids, changes) =>
    api.post("/media-items/mark-files/", { file_ids, ...changes }),
  subtitleTick: (id, payload) =>
    api.post(`/media-items/${id}/subtitle-tick/`, payload),
  toggleWatch: (id) => api.post(`/media-items/${id}/toggle-watch/`, {}),
  // imdbId only for a title that has none yet.
  fetch: (id, imdbId) =>
    api.post(`/media-items/${id}/fetch/`, imdbId ? { imdb_id: imdbId } : {}),
};

export const watchlistApi = {
  list: () => listAll("/watchlists/"),
  create: (name) => api.post("/watchlists/", { name }),
  rename: (id, name) => api.patch(`/watchlists/${id}/`, { name }),
  remove: (id) => api.del(`/watchlists/${id}/`),
  add: (id, media_ids) => api.post(`/watchlists/${id}/add/`, { media_ids }),
  matchLine: (line, search) =>
    api.post("/watchlists/match-line/", { line, search }),
  addLines: (id, rows) => api.post(`/watchlists/${id}/add-lines/`, { rows }),
};

export const genreApi = {
  list: () => listAll("/genres/"),
  create: (p) => api.post("/genres/", p),
  update: (id, p) => api.patch(`/genres/${id}/`, p),
  remove: (id) => api.del(`/genres/${id}/`),
};

export const tagApi = {
  list: () => listAll("/tags/"),
  create: (p) => api.post("/tags/", p),
  update: (id, p) => api.patch(`/tags/${id}/`, p),
  remove: (id) => api.del(`/tags/${id}/`),
};

export const personApi = {
  list: () => listAll("/persons/"),
  get: (id) => api.get(`/persons/${id}/`),
  create: (p) => api.post("/persons/", p),
  update: (id, p) => api.patch(`/persons/${id}/`, p),
  remove: (id) => api.del(`/persons/${id}/`),
  filmography: async (id) =>
    unwrapList(await api.get(`/persons/${id}/filmography/`)),
};

export const queueApi = {
  list: () => api.get("/match-queue/"),
  step: (after, drive) => api.post("/match-queue/step/", { after, drive }),
  match: (id, imdbId) =>
    api.post(`/match-queue/${id}/match/`, { imdb_id: imdbId }),
  ignore: (id) => api.post(`/match-queue/${id}/ignore/`),
  reset: (id) => api.post(`/match-queue/${id}/reset/`),
  fetchNext: (after, drive) =>
    api.post("/match-queue/fetch-next/", { after, drive }),
  fetch: (id) => api.post(`/match-queue/${id}/fetch/`),
  unlink: (id) => api.post(`/match-queue/${id}/unlink/`),
};

export const driveApi = {
  list: () => listAll("/hard-drives/"),
  update: (id, p) => api.patch(`/hard-drives/${id}/`, p),
  remove: (id) => api.del(`/hard-drives/${id}/`),
  // Disk endpoints: the backend answers them on its own computer only.
  volumes: () => api.get("/hard-drives/volumes/"),
  browse: (serial, path) =>
    api.get(`/hard-drives/browse/${qs({ serial, path })}`),
  register: (p) => api.post("/hard-drives/register/", p),
  bind: (id, p) => api.post(`/hard-drives/${id}/bind/`, p),
  refresh: () => api.post("/hard-drives/refresh/"),
  scan: (id) => api.post(`/hard-drives/${id}/scan/`),
  add: (id, paths, since) =>
    api.post(`/hard-drives/${id}/add/`, { paths, since }),
  replace: (id, file, path, since) =>
    api.post(`/hard-drives/${id}/replace/`, { file, path, since }),
  // {files: [id, ...]} or {all: true}: only records of missing files.
  forget: (id, body) => api.post(`/hard-drives/${id}/forget/`, body),
};

// Standard folder names; like the drive scan, this computer only.
export const renameApi = {
  preview: (drive, update) =>
    api.get(`/rename/${qs({ drive, update: update ? 1 : "" })}`),
  apply: (drive, rows, update) =>
    api.post("/rename/apply/", { drive, rows, update }),
  history: () => api.get("/rename/history/"),
  undo: (batch) => api.post("/rename/undo/", { batch }),
};

export const episodeApi = {
  toggle: (id, status) =>
    api.post(`/episodes/${id}/toggle/`, status ? { watch_status: status } : {}),
};

// ---------- Snapshot: the whole archive in one call (offline copy) ----------
export const snapshotApi = {
  get: () => api.get("/snapshot/"),
};

// ---------- Bulk import / scan / IMDb / ingest (Phases 5-6 endpoints) ----------
export const bulkApi = {
  import: (rows, mode = "skip") =>
    api.post("/bulk-import/", {
      rows: rows.map((r) => ({ ...r, skip_duplicates: mode !== "create" })),
      mode,
    }),
};

export const scanApi = {
  scan: (path) => api.post("/scan/", { path }),
  imdbSearch: (q, year, type) =>
    api.get(`/imdb/search/${qs({ q, year, type })}`),
  imdbDetails: (imdb_id) => api.get(`/imdb/search/${qs({ imdb_id })}`),
  // User Story 3: mixed bulk list (ids / URLs / titles / filenames), one item
  // per line -> review rows with suggested matches, confidence & candidates.
  bulkMatch: (lines, delay_ms = 300) =>
    api.post("/bulk-match/", { lines, delay_ms }),
  ingest: (selections) => api.post("/ingest/", { selections }),
};

// ---------- IMDb connection (aws-waf-token + User-Agent) ----------
// The token can be saved and removed but the backend never returns it.
export const imdbApi = {
  getCredentials: () => api.get("/imdb/credentials/"),
  setCredentials: (payload) => api.put("/imdb/credentials/", payload),
  clearCredentials: () => api.del("/imdb/credentials/"),
  test: (imdb_id) => api.post("/imdb/test/", imdb_id ? { imdb_id } : {}),
};

// ---------- Series: seasons and episodes on demand ----------
export const seriesApi = {
  refreshSeasons: (mediaId) =>
    api.post(`/media-items/${mediaId}/refresh-seasons/`),
  fetchSeason: (seasonId) => api.post(`/seasons/${seasonId}/fetch-episodes/`),
  assignFile: (mediaId, payload) =>
    api.post(`/media-items/${mediaId}/assign-file/`, payload),
};
