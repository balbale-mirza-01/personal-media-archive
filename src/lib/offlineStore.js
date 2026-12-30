// Offline copy of the archive in IndexedDB (no extra dependency).
//
// It holds the rows exactly as /api/snapshot/ sends them, one object store per
// collection keyed by id, plus a "meta" store. The app maps them with the same
// mappers as live data, so an old copy stays readable if a mapper changes, and
// a later sync can merge single rows by id.
//
// Every function rejects with a readable Error: nothing is swallowed.

const DB_NAME = "mkbs_offline";
const DB_VERSION = 2; // 2: watchlists
export const COLLECTIONS = [
  "media",
  "genres",
  "tags",
  "persons",
  "hard_drives",
  "watchlists",
];
const META = "meta";
const META_KEY = "snapshot";

function open() {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("Offline storage (IndexedDB) is not available."));
      return;
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      for (const name of COLLECTIONS) {
        if (!db.objectStoreNames.contains(name))
          db.createObjectStore(name, { keyPath: "id" });
      }
      if (!db.objectStoreNames.contains(META))
        db.createObjectStore(META, { keyPath: "key" });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () =>
      reject(
        new Error(
          `Could not open the offline copy: ${req.error?.message || "unknown error"}`,
        ),
      );
    req.onblocked = () =>
      reject(new Error("The offline copy is locked by another tab."));
  });
}

// Runs work(tx) in one transaction; resolves with its return value once the
// transaction has committed.
async function run(stores, mode, work) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(stores, mode);
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onerror = () =>
        reject(new Error(tx.error?.message || "Offline storage failed."));
      tx.onabort = () =>
        reject(
          new Error(
            tx.error?.name === "QuotaExceededError"
              ? "Not enough browser storage for the offline copy."
              : tx.error?.message || "Offline storage was cancelled.",
          ),
        );
      result = work(tx);
    });
  } finally {
    db.close();
  }
}

// Replaces the stored copy with `snapshot` (the /api/snapshot/ response) in one
// transaction: either the whole new copy is stored or the old one stays.
export async function saveSnapshot(snapshot) {
  const meta = {
    key: META_KEY,
    schema_version: snapshot.schema_version ?? 1,
    generated_at: snapshot.generated_at || null,
    synced_at: new Date().toISOString(),
    counts: Object.fromEntries(
      COLLECTIONS.map((c) => [c, (snapshot[c] || []).length]),
    ),
  };
  await run([...COLLECTIONS, META], "readwrite", (tx) => {
    for (const name of COLLECTIONS) {
      const store = tx.objectStore(name);
      store.clear();
      (snapshot[name] || []).forEach((row, position) => {
        if (row?.id == null) return;
        // `_pos` keeps the server's order (keys would sort by id).
        store.put({ ...row, _pos: position });
      });
    }
    tx.objectStore(META).put(meta);
  });
  return meta;
}

// The stored copy as {meta, media, genres, tags, persons, hard_drives}, or
// null when there is none.
export async function loadSnapshot() {
  return run([...COLLECTIONS, META], "readonly", (tx) => {
    const out = { meta: null };
    const metaReq = tx.objectStore(META).get(META_KEY);
    for (const name of COLLECTIONS) out[name] = [];
    metaReq.onsuccess = () => {
      out.meta = metaReq.result || null;
    };
    for (const name of COLLECTIONS) {
      const req = tx.objectStore(name).getAll();
      req.onsuccess = () => {
        out[name] = req.result
          .sort((a, b) => (a._pos ?? 0) - (b._pos ?? 0))
          .map((stored) => {
            const row = { ...stored };
            delete row._pos;
            return row;
          });
      };
    }
    return out;
  }).then((out) => (out.meta ? out : null));
}

export async function getSnapshotMeta() {
  return run([META], "readonly", (tx) => {
    const holder = { meta: null };
    const req = tx.objectStore(META).get(META_KEY);
    req.onsuccess = () => {
      holder.meta = req.result || null;
    };
    return holder;
  }).then((h) => h.meta);
}

export async function clearSnapshot() {
  await run([...COLLECTIONS, META], "readwrite", (tx) => {
    for (const name of [...COLLECTIONS, META]) tx.objectStore(name).clear();
  });
}
