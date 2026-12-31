import React, {
  createContext,
  useContext,
  useEffect,
  useState,
  useCallback,
  useRef,
} from "react";
import { emptyDb } from "./store";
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
  watchlistApi,
  authApi,
  bulkApi,
} from "@/api/endpoints";
import {
  mediaFromApi,
  fileFromApi,
  seasonFromApi,
  mediaToApi,
  mediaPatchToApi,
  genreFromApi,
  genreToApi,
  tagFromApi,
  tagToApi,
  personFromApi,
  watchlistFromApi,
  personToApi,
  driveFromApi,
  driveToApi,
} from "@/api/mappers";

const StoreContext = createContext(null);

// The rows of /api/snapshot/ (or of an offline copy) as the app's db shape.
function dbFromSnapshot(snap) {
  return {
    media: (snap.media || []).map(mediaFromApi),
    genres: (snap.genres || []).map(genreFromApi),
    tags: (snap.tags || []).map(tagFromApi),
    persons: (snap.persons || []).map(personFromApi),
    hardDrives: (snap.hard_drives || []).map(driveFromApi),
    watchlists: (snap.watchlists || []).map(watchlistFromApi),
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
  const [media, genres, tags, persons, drives, watchlists] = await Promise.all([
    mediaApi.list(),
    genreApi.list(),
    tagApi.list(),
    personApi.list(),
    driveApi.list(),
    watchlistApi.list(),
  ]);
  return {
    schema_version: 1,
    generated_at: new Date().toISOString(),
    media,
    genres,
    tags,
    persons,
    hard_drives: drives,
    watchlists,
  };
}

const SNAPSHOT_SAVE_DELAY_MS = 3000; // after the last write
const SNAPSHOT_REFRESH_MS = 10 * 60 * 1000; // while the tab is visible
const RECONNECT_POLL_MS = 30 * 1000; // while offline and the tab is visible

export function StoreProvider({ children }) {
  const [db, setDb] = useState(() => emptyDb());
  // "api"     = live data from the Django backend (writable)
  // "offline" = read-only copy from IndexedDB (backend not reachable)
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
    if (modeRef.current !== "api") throw new OfflineReadOnlyError();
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

  // Once the live data is there, check which drives are plugged in. Fails
  // quietly on another computer; the Library page reports errors itself.
  useEffect(() => {
    if (mode !== "api") return;
    driveApi
      .refresh()
      .then((rows) =>
        setDb((d) => ({ ...d, hardDrives: rows.map(driveFromApi) })),
      )
      .catch(() => {});
  }, [mode, hydrateTick]);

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
      const created = await mediaApi.create(mediaToApi(media));
      const item = mediaFromApi(created);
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
      const updated = await mediaApi.patch(id, mediaPatchToApi(patch));
      const item = mediaFromApi(updated);
      update((d) => {
        const i = d.media.findIndex((m) => m.id === String(id));
        if (i >= 0) d.media[i] = item;
        return d;
      });
      return item;
    },
    [update],
  );

  const deleteMedia = useCallback(
    async (id) => {
      assertWritable();
      await mediaApi.remove(id);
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
      // Re-reading the title failed: at least show the new status.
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
  const refreshSeasons = useCallback(
    async (mediaId) => {
      assertWritable();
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
        if (data.files) m.files = data.files.map(fileFromApi);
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

  const assignEpisodeFile = useCallback(
    async (mediaId, payload) => {
      assertWritable();
      const fresh = mediaFromApi(await seriesApi.assignFile(mediaId, payload));
      update((d) => {
        const i = d.media.findIndex((m) => m.id === String(mediaId));
        if (i >= 0) d.media[i] = fresh;
        return d;
      });
    },
    [update],
  );

  // The user's own answer for each file; null goes back to the scan's.
  const setSubtitle = useCallback(
    async (mediaId, fileIds, lang, has) => {
      assertWritable();
      for (const file of fileIds) {
        const fresh = mediaFromApi(
          await mediaApi.subtitleTick(mediaId, {
            file: Number(file),
            lang,
            has,
          }),
        );
        update((d) => {
          const i = d.media.findIndex((m) => m.id === String(mediaId));
          if (i >= 0) d.media[i] = fresh;
          return d;
        });
      }
    },
    [update],
  );

  // ================= Genre CRUD =================
  const addGenre = useCallback(
    async (g) => {
      assertWritable();
      const item = genreFromApi(await genreApi.create(genreToApi(g)));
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
      const item = genreFromApi(await genreApi.update(id, genreToApi(patch)));
      update((d) => {
        const i = d.genres.findIndex((x) => x.id === String(id));
        if (i >= 0) d.genres[i] = { ...d.genres[i], ...item };
        return d;
      });
    },
    [update],
  );
  const deleteGenre = useCallback(
    async (id) => {
      assertWritable();
      try {
        await genreApi.remove(id);
      } catch {
        /* still drop locally so UI stays consistent on stale deletes */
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
      const item = personFromApi(await personApi.create(personToApi(p)));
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
      const item = personFromApi(
        await personApi.update(id, personToApi(patch)),
      );
      update((d) => {
        const i = d.persons.findIndex((x) => x.id === String(id));
        if (i >= 0) d.persons[i] = { ...d.persons[i], ...item };
        return d;
      });
    },
    [update],
  );
  const deletePerson = useCallback(
    async (id) => {
      assertWritable();
      try {
        await personApi.remove(id);
      } catch {
        /* ignore stale deletes */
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
  const putDrive = useCallback(
    (item) =>
      update((d) => {
        const i = d.hardDrives.findIndex((x) => x.id === item.id);
        if (i >= 0) d.hardDrives[i] = item;
        else d.hardDrives.push(item);
        return d;
      }),
    [update],
  );
  const registerDrive = useCallback(
    async (payload) => {
      assertWritable();
      putDrive(driveFromApi(await driveApi.register(payload)));
    },
    [putDrive],
  );
  const bindDrive = useCallback(
    async (id, payload) => {
      assertWritable();
      putDrive(driveFromApi(await driveApi.bind(id, payload)));
    },
    [putDrive],
  );
  const updateHardDrive = useCallback(
    async (id, patch) => {
      assertWritable();
      putDrive(
        driveFromApi(await driveApi.update(id, driveToApi(patch))),
      );
    },
    [putDrive],
  );
  const deleteHardDrive = useCallback(
    async (id) => {
      assertWritable();
      await driveApi.remove(id);
      // Reload: the drive's files changed with it.
      setHydrateTick((x) => x + 1);
    },
    [],
  );
  // Ask the computer which drives are plugged in right now.
  const refreshDrives = useCallback(async () => {
    assertWritable();
    const drives = (await driveApi.refresh()).map(driveFromApi);
    update((d) => ({ ...d, hardDrives: drives }));
  }, [update]);

  // Drops the records of missing files, then reloads: episode rows and drive
  // folders can change with them.
  const forgetFiles = useCallback(
    async (driveId, body) => {
      assertWritable();
      const res = await driveApi.forget(driveId, body);
      update((d) => {
        for (const m of d.media) {
          m.files = m.files.filter(
            (f) =>
              !f.missing_since ||
              String(f.hard_drive_id) !== String(driveId) ||
              !(body.all || body.files.includes(Number(f.id))),
          );
        }
        return d;
      });
      setHydrateTick((x) => x + 1);
      return res.forgotten;
    },
    [update],
  );

  // ================= Tag CRUD =================
  const addTag = useCallback(
    async (t) => {
      assertWritable();
      const item = tagFromApi(await tagApi.create(tagToApi(t)));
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
      const item = tagFromApi(await tagApi.update(id, tagToApi(patch)));
      update((d) => {
        const i = d.tags.findIndex((x) => x.id === String(id));
        if (i >= 0) d.tags[i] = { ...d.tags[i], ...item };
        return d;
      });
    },
    [update],
  );
  const deleteTag = useCallback(
    async (id) => {
      assertWritable();
      try {
        await tagApi.remove(id);
      } catch {
        /* ignore stale deletes */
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
      await mediaApi.bulkAddTags(mediaIds, tagIds.map(Number));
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
      await mediaApi.bulkDelete(ids);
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
      await mediaApi.bulkAddGenres(ids, genreIds.map(Number));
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
  // Marks only: a scan of the target drive moves the records.
  const planMove = useCallback(
    async (ids, hardDriveId) => {
      assertWritable();
      const target = hardDriveId ? String(hardDriveId) : null;
      const res = await mediaApi.planMove(ids, target && Number(target));
      update((d) => {
        d.media = d.media.map((m) =>
          ids.includes(m.id)
            ? {
                ...m,
                files: (m.files || []).map((f) => {
                  if (!target || f.hard_drive_id === target)
                    return { ...f, move_to: null };
                  return f.hard_drive_id && !f.missing_since && !f.to_delete
                    ? { ...f, move_to: target }
                    : f;
                }),
              }
            : m,
        );
        return d;
      });
      return res;
    },
    [update],
  );

  // changes: {to_delete: true|false} or {move_to: null}.
  const markFiles = useCallback(
    async (fileIds, changes) => {
      assertWritable();
      await mediaApi.markFiles(fileIds.map(Number), changes);
      const local = changes.to_delete ? { ...changes, move_to: null } : changes;
      update((d) => {
        d.media = d.media.map((m) => ({
          ...m,
          files: (m.files || []).map((f) =>
            fileIds.includes(f.id) ? { ...f, ...local } : f,
          ),
        }));
        return d;
      });
    },
    [update],
  );

  // Both reload: titles, their status and their lists can all change.
  const addToWatchlist = useCallback(async (listId, mediaIds) => {
    assertWritable();
    const res = await watchlistApi.add(listId, mediaIds.map(Number));
    setHydrateTick((x) => x + 1);
    return res;
  }, []);
  const addLines = useCallback(async (listId, rows) => {
    assertWritable();
    const res = await watchlistApi.addLines(listId, rows);
    setHydrateTick((x) => x + 1);
    return res;
  }, []);
  const matchLine = useCallback(async (line, search) => {
    assertWritable();
    return watchlistApi.matchLine(line, search);
  }, []);

  const toggleWatch = useCallback(
    async (id) => {
      assertWritable();
      const item = mediaFromApi(await mediaApi.toggleWatch(id));
      update((d) => {
        const i = d.media.findIndex((m) => m.id === String(id));
        if (i >= 0) d.media[i] = item;
        return d;
      });
      return item;
    },
    [update],
  );

  // ================= Watchlists =================
  // A failure (a name already used) is thrown with the server's words.
  const addWatchlist = useCallback(
    async (name) => {
      assertWritable();
      const item = watchlistFromApi(await watchlistApi.create(name));
      update((d) => {
        d.watchlists.push(item);
        return d;
      });
      return item;
    },
    [update],
  );
  const renameWatchlist = useCallback(
    async (id, name) => {
      assertWritable();
      const item = watchlistFromApi(await watchlistApi.rename(id, name));
      update((d) => {
        d.watchlists = d.watchlists.map((w) => (w.id === item.id ? item : w));
        return d;
      });
    },
    [update],
  );
  const deleteWatchlist = useCallback(
    async (id) => {
      assertWritable();
      await watchlistApi.remove(id);
      update((d) => {
        d.watchlists = d.watchlists.filter((w) => w.id !== id);
        d.media = d.media.map((m) => ({
          ...m,
          watchlist_entries: (m.watchlist_entries || []).filter(
            (e) => e.watchlist !== id,
          ),
        }));
        return d;
      });
    },
    [update],
  );

  // ================= IMDb details of one title =================
  // New people, genres and tags come with it: the caller calls refresh() when
  // it has finished.
  const fetchDetails = useCallback(
    async (id, imdbId) => {
      assertWritable();
      const res = await mediaApi.fetch(id, imdbId);
      const item = mediaFromApi(res.item);
      update((d) => {
        const i = d.media.findIndex((m) => m.id === String(id));
        if (i >= 0) d.media[i] = item;
        return d;
      });
      return { ...res, item };
    },
    [update],
  );

  // ================= Offline copy and bulk import =================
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

  // Merge a list of parsed rows into the catalog.
  // mode: "create" | "skip" | "update" (on imdb_id / title+year duplicates)
  const bulkImportMedia = useCallback(
    async (rows, mode = "create") => {
      assertWritable();
      const res = await bulkApi.import(rows, mode);
      // Reload: an import can add titles, genres and tags.
      setHydrateTick((x) => x + 1);
      return {
        created: res.created ?? 0,
        updated: res.updated ?? 0,
        skipped: res.skipped ?? 0,
        total: res.total ?? rows.length,
        errors: res.errors ?? [],
        warnings: res.warnings ?? [],
      };
    },
    [],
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
    assignEpisodeFile,
    setSubtitle,
    toggleWatch,
    addWatchlist,
    renameWatchlist,
    deleteWatchlist,
    fetchDetails,
    addGenre,
    updateGenre,
    deleteGenre,
    addPerson,
    updatePerson,
    deletePerson,
    registerDrive,
    bindDrive,
    refreshDrives,
    forgetFiles,
    updateHardDrive,
    deleteHardDrive,
    addTag,
    updateTag,
    deleteTag,
    bulkAddTags,
    bulkDeleteMedia,
    bulkAddGenres,
    planMove,
    markFiles,
    addToWatchlist,
    addLines,
    matchLine,
    bulkImportMedia,
    syncLocalFromBackend,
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
