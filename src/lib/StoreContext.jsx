import React, {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  useRef,
} from "react";
import { saveDB, uid, emptyDb, emptyMediaDefaults } from "./store";
import { getToken, setToken } from "@/api/client";
import { getDemoUser } from "./demoAuth";
import { pingBackend } from "./backendStatus";
import { OfflineReadOnlyError } from "./errors";
import { saveSnapshot, loadSnapshot, clearSnapshot } from "./offlineStore";
import {
  mediaApi,
  genreApi,
  tagApi,
  personApi,
  driveApi,
  episodeApi,
  seriesApi,
  snapshotApi,
  authApi,
  bulkApi,
} from "@/api/endpoints";
import {
  mediaFromApi,
  seasonFromApi,
  mediaToApi,
  mediaPatchToApi,
  genreFromApi,
  genreToApi,
  tagFromApi,
  tagToApi,
  personFromApi,
  personToApi,
  driveFromApi,
  driveToApi,
} from "@/api/mappers";

const StoreContext = createContext(null);

// One-time migration for databases persisted before the Tags feature:
// backfill tag_ids arrays and add an (empty) tag collection.
function migrate(db) {
  let changed = false;
  if (!Array.isArray(db.tags)) {
    db.tags = [];
    changed = true;
  }
  for (const m of db.media || []) {
    if (!Array.isArray(m.tag_ids)) {
      m.tag_ids = [];
      changed = true;
    }
  }
  return changed ? db : null;
}

// The rows of /api/snapshot/ (or of an offline copy) as the app's db shape.
function dbFromSnapshot(snap) {
  return {
    media: (snap.media || []).map(mediaFromApi),
    genres: (snap.genres || []).map(genreFromApi),
    tags: (snap.tags || []).map(tagFromApi),
    persons: (snap.persons || []).map(personFromApi),
    hardDrives: (snap.hard_drives || []).map(driveFromApi),
  };
}

// The whole archive from the backend. Falls back to the list endpoints when
// the backend predates /api/snapshot/.
async function fetchSnapshot() {
  try {
    return await snapshotApi.get();
  } catch (e) {
    if (e?.status !== 404) throw e;
  }
  const [media, genres, tags, persons, drives] = await Promise.all([
    mediaApi.list(),
    genreApi.list(),
    tagApi.list(),
    personApi.list(),
    driveApi.list(),
  ]);
  return {
    schema_version: 1,
    generated_at: new Date().toISOString(),
    media,
    genres,
    tags,
    persons,
    hard_drives: drives,
  };
}

const SNAPSHOT_SAVE_DELAY_MS = 3000; // after the last write
const SNAPSHOT_REFRESH_MS = 10 * 60 * 1000; // while the tab is visible
const RECONNECT_POLL_MS = 30 * 1000; // while offline and the tab is visible

export function StoreProvider({ children }) {
  const [db, setDb] = useState(() => emptyDb());
  // "api"     = live data from the Django backend (writable)
  // "offline" = read-only copy from IndexedDB (backend not reachable)
  // "local"   = legacy writable browser store; only entered by importData()
  const [mode, setMode] = useState("offline");
  const [ready, setReady] = useState(false);
  const [syncError, setSyncError] = useState(null);
  // {synced_at, generated_at, counts} of the stored offline copy, or null.
  const [snapshotMeta, setSnapshotMeta] = useState(null);
  // True when offline and no copy has ever been stored.
  const [noSnapshot, setNoSnapshot] = useState(false);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  // Every write goes through this first: the offline copy is read-only.
  const assertWritable = useCallback(() => {
    if (modeRef.current === "offline") throw new OfflineReadOnlyError();
  }, []);

  // ---- Keep the stored offline copy current ----
  // After a write (once things are quiet for a moment) pull the whole archive
  // again and store it, so the copy matches the server, not our own guess.
  const saveTimer = useRef(null);
  const scheduleSnapshotSave = useCallback(() => {
    if (modeRef.current !== "api") return;
    clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(async () => {
      if (modeRef.current !== "api") return;
      try {
        setSnapshotMeta(await saveSnapshot(await fetchSnapshot()));
      } catch {
        /* the previous copy stays; the next write or refresh tries again */
      }
    }, SNAPSHOT_SAVE_DELAY_MS);
  }, []);
  useEffect(() => () => clearTimeout(saveTimer.current), []);

  const update = useCallback(
    (updater) => {
      setDb((prev) =>
        typeof updater === "function"
          ? updater(structuredClone(prev))
          : updater,
      );
      scheduleSnapshotSave();
    },
    [scheduleSnapshotSave],
  );

  // Persist to localStorage only in the legacy local mode.
  useEffect(() => {
    if (modeRef.current === "local") saveDB(db);
  }, [db, mode]);

  // ---- The one loader: backend if reachable, else the stored copy ----
  const prevToken = useRef(getToken());
  const adoptToken = (token) => {
    prevToken.current = token; // so the token watcher below does not re-load
    setToken(token);
  };
  // Signs in again with the demo account the user logged in with.
  const demoLogin = async () => {
    const user = getDemoUser();
    if (!user?.role) return false;
    try {
      const res = await authApi.token(user.role, "demo1234");
      if (res?.token) {
        adoptToken(res.token);
        return true;
      }
    } catch {
      /* backend not reachable */
    }
    return false;
  };

  const loadSeq = useRef(0);
  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    let snap = null;
    let failure = null;
    if (!getToken()) await demoLogin();
    if (getToken()) {
      try {
        snap = await fetchSnapshot();
      } catch (e) {
        if (e?.status === 401) {
          // Token no longer valid (for example a reset database).
          adoptToken(null);
          if (await demoLogin()) {
            try {
              snap = await fetchSnapshot();
            } catch (e2) {
              failure = e2;
            }
          }
        } else {
          failure = e;
        }
      }
    }
    if (seq !== loadSeq.current) return null; // a newer load took over

    if (snap) {
      let storeError = null;
      try {
        setSnapshotMeta(await saveSnapshot(snap));
      } catch (e) {
        storeError = `Offline copy not saved: ${e.message}`;
      }
      if (seq !== loadSeq.current) return null;
      setDb(dbFromSnapshot(snap));
      setMode("api");
      setNoSnapshot(false);
      setSyncError(storeError);
      setReady(true);
      return { mode: "api", db: dbFromSnapshot(snap) };
    }

    // Backend not reachable: open the stored copy, read-only.
    let stored = null;
    let storeError = null;
    try {
      stored = await loadSnapshot();
    } catch (e) {
      storeError = e.message;
    }
    if (seq !== loadSeq.current) return null;
    const offlineDb = stored ? dbFromSnapshot(stored) : emptyDb();
    setDb(offlineDb);
    setSnapshotMeta(stored ? stored.meta : null);
    setNoSnapshot(!stored);
    setMode("offline");
    setSyncError(
      storeError || failure?.message || (getToken() ? null : "Not signed in"),
    );
    setReady(true);
    return { mode: "offline", db: offlineDb };
    // demoLogin and adoptToken only use refs and module functions
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [hydrateTick, setHydrateTick] = useState(0);
  useEffect(() => {
    load();
  }, [load, hydrateTick]);

  // Re-load whenever the API token appears or disappears (login/logout).
  useEffect(() => {
    const check = () => {
      const t = getToken();
      if (t !== prevToken.current) {
        prevToken.current = t;
        setHydrateTick((x) => x + 1);
      }
    };
    const iv = setInterval(check, 800);
    window.addEventListener("focus", check);
    return () => {
      clearInterval(iv);
      window.removeEventListener("focus", check);
    };
  }, []);

  // While online: refresh the data and the stored copy every 10 minutes.
  useEffect(() => {
    if (mode !== "api") return;
    const iv = setInterval(() => {
      if (!document.hidden) load();
    }, SNAPSHOT_REFRESH_MS);
    return () => clearInterval(iv);
  }, [mode, load]);

  // While offline: look for the backend every 30 seconds and switch back.
  const [reconnecting, setReconnecting] = useState(false);
  const reconnect = useCallback(async () => {
    setReconnecting(true);
    try {
      return await load();
    } finally {
      setReconnecting(false);
    }
  }, [load]);
  useEffect(() => {
    if (mode !== "offline" || !ready) return;
    const tryReconnect = async () => {
      if (document.hidden) return;
      if (await pingBackend()) load();
    };
    const iv = setInterval(tryReconnect, RECONNECT_POLL_MS);
    window.addEventListener("online", tryReconnect);
    return () => {
      clearInterval(iv);
      window.removeEventListener("online", tryReconnect);
    };
  }, [mode, ready, load]);

  // ================= Media CRUD =================
  const addMedia = useCallback(
    async (media) => {
      assertWritable();
      if (modeRef.current === "api") {
        const created = await mediaApi.create(mediaToApi(media));
        const item = mediaFromApi(created);
        update((d) => {
          d.media.unshift(item);
          return d;
        });
        return item;
      }
      const item = { id: uid("m"), ...media };
      update((d) => {
        d.media.unshift(item);
        return d;
      });
      return item;
    },
    [update],
  );

  const updateMedia = useCallback(
    async (id, patch) => {
      assertWritable();
      if (modeRef.current === "api") {
        const updated = await mediaApi.patch(id, mediaPatchToApi(patch));
        const item = mediaFromApi(updated);
        update((d) => {
          const i = d.media.findIndex((m) => m.id === String(id));
          if (i >= 0) d.media[i] = item;
          return d;
        });
        return item;
      }
      update((d) => {
        const i = d.media.findIndex((m) => m.id === id);
        if (i >= 0) d.media[i] = { ...d.media[i], ...patch };
        return d;
      });
    },
    [update],
  );

  const deleteMedia = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        await mediaApi.remove(id);
      }
      update((d) => {
        d.media = d.media.filter((m) => m.id !== String(id));
        return d;
      });
    },
    [update],
  );

  const setEpisodeStatus = useCallback(
    async (mediaId, episodeId, status) => {
      assertWritable();
      if (modeRef.current === "api") {
        await episodeApi.toggle(episodeId, status);
        // Refresh just this item so season/series rollups stay authoritative.
        try {
          const fresh = mediaFromApi(await mediaApi.get(mediaId));
          update((d) => {
            const i = d.media.findIndex((m) => m.id === String(mediaId));
            if (i >= 0) d.media[i] = fresh;
            return d;
          });
          return;
        } catch {
          /* fall through to optimistic update */
        }
      }
      update((d) => {
        const m = d.media.find((x) => x.id === mediaId);
        if (!m || !m.seasons) return d;
        for (const s of m.seasons) {
          const ep = (s.episodes || []).find((e) => e.id === episodeId);
          if (ep) {
            ep.watch_status = status;
            break;
          }
        }
        return d;
      });
    },
    [update],
  );

  // ================= Series: seasons and episodes from IMDb =================
  // Both need the backend (the scraper lives there).
  const refreshSeasons = useCallback(
    async (mediaId) => {
      assertWritable();
      if (modeRef.current !== "api")
        throw new Error("Loading seasons from IMDb needs the backend.");
      const data = await seriesApi.refreshSeasons(mediaId);
      const fresh = mediaFromApi(data.series);
      update((d) => {
        const i = d.media.findIndex((m) => m.id === String(mediaId));
        if (i >= 0) d.media[i] = fresh;
        return d;
      });
      return { created: data.created || [], warnings: data.warnings || [] };
    },
    [update],
  );

  const fetchSeasonEpisodes = useCallback(
    async (mediaId, seasonId) => {
      assertWritable();
      if (modeRef.current !== "api")
        throw new Error("Loading episodes from IMDb needs the backend.");
      const data = await seriesApi.fetchSeason(seasonId);
      const season = seasonFromApi(data.season);
      update((d) => {
        const m = d.media.find((x) => x.id === String(mediaId));
        if (!m) return d;
        const i = (m.seasons || []).findIndex((s) => s.id === season.id);
        if (i >= 0) m.seasons[i] = season;
        m.watch_status = data.series.watch_status;
        m.imdb_rating = data.series.imdb_rating;
        m.episodes_total = data.series.episodes_total;
        return d;
      });
      return {
        created: data.created,
        updated: data.updated,
        warnings: data.warnings || [],
      };
    },
    [update],
  );

  // ================= Genre CRUD =================
  const addGenre = useCallback(
    async (g) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = genreFromApi(await genreApi.create(genreToApi(g)));
        update((d) => {
          d.genres.push(item);
          return d;
        });
        return item;
      }
      const item = { id: uid("g"), ...g };
      update((d) => {
        d.genres.push(item);
        return d;
      });
      return item;
    },
    [update],
  );
  const updateGenre = useCallback(
    async (id, patch) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = genreFromApi(await genreApi.update(id, genreToApi(patch)));
        update((d) => {
          const i = d.genres.findIndex((x) => x.id === String(id));
          if (i >= 0) d.genres[i] = { ...d.genres[i], ...item };
          return d;
        });
        return;
      }
      update((d) => {
        const i = d.genres.findIndex((x) => x.id === id);
        if (i >= 0) d.genres[i] = { ...d.genres[i], ...patch };
        return d;
      });
    },
    [update],
  );
  const deleteGenre = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        try {
          await genreApi.remove(id);
        } catch {
          /* still drop locally so UI stays consistent on stale deletes */
        }
      }
      update((d) => {
        d.genres = d.genres.filter(
          (x) => x.id !== String(id) && x.parent_genre_id !== String(id),
        );
        d.media = d.media.map((m) => ({
          ...m,
          genre_ids: (m.genre_ids || []).filter((gid) => gid !== String(id)),
        }));
        return d;
      });
    },
    [update],
  );

  // ================= Person CRUD =================
  const addPerson = useCallback(
    async (p) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = personFromApi(await personApi.create(personToApi(p)));
        update((d) => {
          d.persons.push(item);
          return d;
        });
        return item;
      }
      const item = { id: uid("p"), ...p };
      update((d) => {
        d.persons.push(item);
        return d;
      });
      return item;
    },
    [update],
  );
  const updatePerson = useCallback(
    async (id, patch) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = personFromApi(
          await personApi.update(id, personToApi(patch)),
        );
        update((d) => {
          const i = d.persons.findIndex((x) => x.id === String(id));
          if (i >= 0) d.persons[i] = { ...d.persons[i], ...item };
          return d;
        });
        return;
      }
      update((d) => {
        const i = d.persons.findIndex((x) => x.id === id);
        if (i >= 0) d.persons[i] = { ...d.persons[i], ...patch };
        return d;
      });
    },
    [update],
  );
  const deletePerson = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        try {
          await personApi.remove(id);
        } catch {
          /* ignore stale deletes */
        }
      }
      update((d) => {
        d.persons = d.persons.filter((x) => x.id !== String(id));
        d.media = d.media.map((m) => ({
          ...m,
          cast: (m.cast || []).filter((c) => c.person_id !== String(id)),
          crew: (m.crew || []).filter((c) => c.person_id !== String(id)),
        }));
        return d;
      });
    },
    [update],
  );

  // ================= Hard drive CRUD =================
  const addHardDrive = useCallback(
    async (h) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = driveFromApi(await driveApi.create(driveToApi(h)));
        update((d) => {
          d.hardDrives.push(item);
          return d;
        });
        return item;
      }
      const item = { id: uid("hd"), ...h };
      update((d) => {
        d.hardDrives.push(item);
        return d;
      });
      return item;
    },
    [update],
  );
  const updateHardDrive = useCallback(
    async (id, patch) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = driveFromApi(await driveApi.update(id, driveToApi(patch)));
        update((d) => {
          const i = d.hardDrives.findIndex((x) => x.id === String(id));
          if (i >= 0) d.hardDrives[i] = { ...d.hardDrives[i], ...item };
          return d;
        });
        return;
      }
      update((d) => {
        const i = d.hardDrives.findIndex((x) => x.id === id);
        if (i >= 0) d.hardDrives[i] = { ...d.hardDrives[i], ...patch };
        return d;
      });
    },
    [update],
  );
  const deleteHardDrive = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        try {
          await driveApi.remove(id);
        } catch {
          /* ignore stale deletes */
        }
      }
      update((d) => {
        d.hardDrives = d.hardDrives.filter((x) => x.id !== String(id));
        return d;
      });
    },
    [update],
  );

  // ================= Tag CRUD =================
  const addTag = useCallback(
    async (t) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = tagFromApi(await tagApi.create(tagToApi(t)));
        update((d) => {
          d.tags.push(item);
          return d;
        });
        return item;
      }
      const item = { id: uid("t"), ...t };
      update((d) => {
        d.tags.push(item);
        return d;
      });
      return item;
    },
    [update],
  );
  const updateTag = useCallback(
    async (id, patch) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = tagFromApi(await tagApi.update(id, tagToApi(patch)));
        update((d) => {
          const i = d.tags.findIndex((x) => x.id === String(id));
          if (i >= 0) d.tags[i] = { ...d.tags[i], ...item };
          return d;
        });
        return;
      }
      update((d) => {
        const i = d.tags.findIndex((x) => x.id === id);
        if (i >= 0) d.tags[i] = { ...d.tags[i], ...patch };
        return d;
      });
    },
    [update],
  );
  const deleteTag = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        try {
          await tagApi.remove(id);
        } catch {
          /* ignore stale deletes */
        }
      }
      update((d) => {
        d.tags = d.tags.filter((x) => x.id !== String(id));
        d.media = d.media.map((m) => ({
          ...m,
          tag_ids: (m.tag_ids || []).filter((tid) => tid !== String(id)),
        }));
        return d;
      });
    },
    [update],
  );
  const bulkAddTags = useCallback(
    async (mediaIds, tagIds) => {
      assertWritable();
      if (modeRef.current === "api") {
        await mediaApi.bulkAddTags(mediaIds, tagIds.map(Number));
      }
      update((d) => {
        d.media = d.media.map((m) =>
          mediaIds.includes(m.id)
            ? {
                ...m,
                tag_ids: [...new Set([...(m.tag_ids || []), ...tagIds])],
              }
            : m,
        );
        return d;
      });
    },
    [update],
  );

  // Bulk genre move/delete used by Catalog selection toolbar
  const bulkDeleteMedia = useCallback(
    async (ids) => {
      assertWritable();
      if (modeRef.current === "api") {
        await mediaApi.bulkDelete(ids);
      }
      update((d) => {
        d.media = d.media.filter((m) => !ids.includes(m.id));
        return d;
      });
    },
    [update],
  );
  const bulkAddGenres = useCallback(
    async (ids, genreIds) => {
      assertWritable();
      if (modeRef.current === "api") {
        await mediaApi.bulkAddGenres(ids, genreIds.map(Number));
      }
      update((d) => {
        d.media = d.media.map((m) =>
          ids.includes(m.id)
            ? {
                ...m,
                genre_ids: [...new Set([...(m.genre_ids || []), ...genreIds])],
              }
            : m,
        );
        return d;
      });
    },
    [update],
  );
  const bulkMoveFiles = useCallback(
    async (ids, hardDriveId) => {
      assertWritable();
      if (modeRef.current === "api") {
        await mediaApi.bulkMoveFiles(ids, Number(hardDriveId));
      }
      update((d) => {
        d.media = d.media.map((m) =>
          ids.includes(m.id)
            ? {
                ...m,
                files: (m.files || []).map((f) => ({
                  ...f,
                  hard_drive_id: String(hardDriveId),
                })),
              }
            : m,
        );
        return d;
      });
    },
    [update],
  );

  const toggleWatch = useCallback(
    async (id) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = mediaFromApi(await mediaApi.toggleWatch(id));
        update((d) => {
          const i = d.media.findIndex((m) => m.id === String(id));
          if (i >= 0) d.media[i] = item;
          return d;
        });
        return item;
      }
      let toggled = null;
      update((d) => {
        const m = d.media.find((x) => x.id === id);
        if (m) {
          m.watch_status =
            m.watch_status === "watched" ? "unwatched" : "watched";
          toggled = m;
        }
        return d;
      });
      return toggled;
    },
    [update],
  );

  const setWatchlist = useCallback(
    async (id, context) => {
      assertWritable();
      if (modeRef.current === "api") {
        const item = mediaFromApi(await mediaApi.setWatchlist(id, context));
        update((d) => {
          const i = d.media.findIndex((m) => m.id === String(id));
          if (i >= 0) d.media[i] = item;
          return d;
        });
        return item;
      }
      let patched = null;
      update((d) => {
        const m = d.media.find((x) => x.id === id);
        if (m) {
          m.watchlist_context = context;
          m.watchlist_added_at =
            context && context !== "none" ? new Date().toISOString() : null;
          patched = m;
        }
        return d;
      });
      return patched;
    },
    [update],
  );

  // ================= Sync / import / bulk import =================
  // Reload everything from the backend and store it as the offline copy.
  const syncLocalFromBackend = useCallback(async () => {
    const result = await load();
    if (!result || result.mode !== "api") {
      throw new Error("Backend not connected. Log in first, then sync.");
    }
    return result.db;
  }, [load]);

  // Forget the stored offline copy (Settings). The data on screen stays.
  const clearOfflineCopy = useCallback(async () => {
    await clearSnapshot();
    setSnapshotMeta(null);
    if (modeRef.current === "offline") {
      setDb(emptyDb());
      setNoSnapshot(true);
    }
  }, []);

  const importData = useCallback((data) => {
    assertWritable();
    if (data && typeof data === "object") {
      setDb((prev) => {
        const next = { ...emptyDb(), ...structuredClone(data) };
        return migrate(next) || next;
      });
      setMode("local");
    }
  }, []);

  // Merge a list of parsed rows into the catalog.
  // mode: "create" | "skip" | "update" (on imdb_id / title+year duplicates)
  const bulkImportMedia = useCallback(
    async (rows, mode = "create") => {
      assertWritable();
      if (modeRef.current === "api") {
        const res = await bulkApi.import(rows, mode);
        // Pull the affected items back from the server.
        try {
          const media = await mediaApi.list();
          update((d) => ({ ...d, media: media.map(mediaFromApi) }));
        } catch {
          /* keep optimistic counts if refresh fails */
        }
        return {
          created: res.created ?? 0,
          updated: res.updated ?? 0,
          skipped: res.skipped ?? 0,
          total: res.total ?? rows.length,
        };
      }
      let created = 0;
      let updated = 0;
      let skipped = 0;
      update((d) => {
        for (const row of rows) {
          const normTitle = (row.title_english || "").toLowerCase().trim();
          const dupIdx = d.media.findIndex(
            (m) =>
              (row.imdb_id && m.imdb_id === row.imdb_id) ||
              (normTitle &&
                m.title_english?.toLowerCase().trim() === normTitle &&
                (row.release_year == null ||
                  m.release_year === Number(row.release_year))),
          );
          if (dupIdx >= 0) {
            if (mode === "update") {
              d.media[dupIdx] = {
                ...d.media[dupIdx],
                ...row,
                id: d.media[dupIdx].id,
              };
              updated++;
            } else {
              skipped++;
            }
          } else {
            d.media.unshift({
              id: uid("m"),
              files: [],
              seasons: [],
              ...emptyMediaDefaults(),
              ...row,
            });
            created++;
          }
        }
        return d;
      });
      return { created, updated, skipped, total: rows.length };
    },
    [update],
  );

  const value = {
    db,
    mode,
    ready,
    syncError,
    refresh: () => setHydrateTick((x) => x + 1),
    addMedia,
    updateMedia,
    deleteMedia,
    setEpisodeStatus,
    refreshSeasons,
    fetchSeasonEpisodes,
    toggleWatch,
    setWatchlist,
    addGenre,
    updateGenre,
    deleteGenre,
    addPerson,
    updatePerson,
    deletePerson,
    addHardDrive,
    updateHardDrive,
    deleteHardDrive,
    addTag,
    updateTag,
    deleteTag,
    bulkAddTags,
    bulkDeleteMedia,
    bulkAddGenres,
    bulkMoveFiles,
    bulkImportMedia,
    syncLocalFromBackend,
    importData,
    // offline copy
    readOnly: mode === "offline",
    snapshotMeta,
    noSnapshot,
    reconnecting,
    reconnect,
    clearOfflineCopy,
  };

  return (
    <StoreContext.Provider value={value}>{children}</StoreContext.Provider>
  );
}

export function useStore() {
  const ctx = useContext(StoreContext);
  if (!ctx) throw new Error("useStore must be used within StoreProvider");
  return ctx;
}
