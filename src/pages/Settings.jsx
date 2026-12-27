import React, { useEffect, useState } from "react";
import {
  RefreshCw,
  Plus,
  Trash2,
  Pencil,
  Database,
  FileJson,
  FileSpreadsheet,
  HardDriveDownload,
  Shapes,
  KeyRound,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { getSnapshotMeta } from "@/lib/offlineStore";
import { formatSynced } from "@/lib/formatSynced";
import { Modal, Field } from "./Genres";
import { ImdbCredentialsPanel } from "@/components/ImdbCredentialsPanel";

export default function Settings() {
  const {
    db,
    mode,
    snapshotMeta,
    syncLocalFromBackend,
    clearOfflineCopy,
    addTag,
    updateTag,
    deleteTag,
  } = useStore();
  const { ro } = useReadOnly();
  const [msg, setMsg] = useState(null);
  const [syncing, setSyncing] = useState(false);

  const flash = (text, tone = "success") =>
    setMsg({ text, tone, id: Date.now() });

  const exportJSON = () => {
    const blob = new Blob([JSON.stringify(db, null, 2)], {
      type: "application/json",
    });
    download(
      blob,
      `media-archive-${new Date().toISOString().slice(0, 10)}.json`,
    );
    flash("Catalog exported as JSON.");
  };

  const exportCSV = () => {
    const rows = [
      [
        "IMDb ID",
        "Title",
        "Type",
        "Year",
        "End Year",
        "IMDb Rating",
        "Personal Rating",
        "Runtime",
        "MPA",
        "Status",
        "Context",
        "Hard Drive",
        "Quality",
        "File Path",
      ],
    ];
    db.media.forEach((m) => {
      const f = m.files?.[0];
      const hd = f
        ? db.hardDrives.find((h) => h.id === f.hard_drive_id)?.label
        : "";
      const q =
        f?.version_tag?.match(/(4K|2160p|1080p|720p|480p|UHD)/i)?.[1] || "";
      rows.push([
        m.imdb_id,
        `"${(m.title_english || "").replace(/"/g, '""')}"`,
        m.type,
        m.release_year,
        m.end_year || "",
        m.imdb_rating,
        m.personal_rating,
        m.runtime,
        m.mpa_rating,
        m.watch_status,
        m.watchlist_context,
        hd,
        q,
        `"${(f?.file_path || "").replace(/"/g, '""')}"`,
      ]);
    });
    const csv = rows.map((r) => r.join(",")).join("\n");
    download(
      new Blob([csv], { type: "text/csv" }),
      `media-archive-${new Date().toISOString().slice(0, 10)}.csv`,
    );
    flash("Catalog exported as CSV.");
  };

  const download = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  };

  // ---- Tags management ----
  const [editingTag, setEditingTag] = useState(null); // 'new' or tag object
  const [tagForm, setTagForm] = useState({ name: "" });

  const submitTag = async (e) => {
    e.preventDefault();
    const name = tagForm.name.trim().toLowerCase().replace(/\s+/g, "-");
    if (!name) return;
    if (editingTag === "new") {
      if (db.tags.some((t) => t.name === name)) {
        flash(`Tag "#${name}" already exists.`, "error");
        return;
      }
    }
    try {
      if (editingTag === "new") {
        await addTag({ name });
        flash(`Tag "#${name}" created.`);
      } else {
        await updateTag(editingTag.id, { name });
        flash(`Tag renamed to "#${name}".`);
      }
      setEditingTag(null);
    } catch (err) {
      flash(`Tag not saved: ${err.message}`, "error");
    }
  };

  const removeTag = (t) => {
    const used = db.media.filter((m) =>
      (m.tag_ids || []).includes(t.id),
    ).length;
    if (
      confirm(
        `Delete tag "#${t.name}"? It will be removed from ${used} media item(s).`,
      )
    ) {
      deleteTag(t.id);
      flash(`Tag "#${t.name}" deleted.`);
    }
  };

  // ---- Offline copy ----
  const [storedMeta, setStoredMeta] = useState(null);
  useEffect(() => {
    let alive = true;
    getSnapshotMeta()
      .then((m) => alive && setStoredMeta(m || null))
      .catch(() => alive && setStoredMeta(null));
    return () => {
      alive = false;
    };
  }, [snapshotMeta, syncing]);
  const onSyncLocal = async () => {
    setSyncing(true);
    try {
      const snapshot = await syncLocalFromBackend();
      flash(
        `Offline copy refreshed (${snapshot.media.length} titles stored).`,
      );
    } catch (e) {
      flash(`Refresh failed: ${e?.message || "backend unreachable"}`, "error");
    } finally {
      setSyncing(false);
    }
  };
  const onClearCopy = async () => {
    if (
      !confirm(
        "Delete the offline copy stored in this browser? Your data in the backend is not touched.",
      )
    )
      return;
    await clearOfflineCopy();
    setStoredMeta(null);
    flash("Offline copy deleted.");
  };

  return (
    <div className="space-y-6 max-w-4xl">
      {msg && (
        <div
          className={`rounded-lg px-4 py-3 text-sm ${msg.tone === "error" ? "bg-rose-50 text-rose-700 dark:bg-rose-500/10 dark:text-rose-300" : "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300"}`}
        >
          {msg.text}
        </div>
      )}

      {/* Backup */}
      <section className="rounded-xl border border-border bg-card p-6">
        <h3 className="font-semibold text-foreground flex items-center gap-2 mb-1">
          <Database className="h-5 w-5 text-teal-500" /> Backup & Export
        </h3>
        <p className="text-sm text-slate-500 dark:text-slate-400 mb-4">
          Export your full catalog as a backup or a spreadsheet. Exports work
          offline too.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <button
            onClick={exportJSON}
            className="flex items-start gap-3 rounded-lg border border-border p-4 hover:border-teal-400 hover:bg-teal-50/30 dark:hover:bg-teal-500/5 transition-colors text-left"
          >
            <FileJson className="h-5 w-5 text-teal-500 mt-0.5" />
            <div>
              <p className="font-medium text-foreground text-sm">Export JSON</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Full backup with all relations
              </p>
            </div>
          </button>
          <button
            onClick={exportCSV}
            className="flex items-start gap-3 rounded-lg border border-border p-4 hover:border-teal-400 hover:bg-teal-50/30 dark:hover:bg-teal-500/5 transition-colors text-left"
          >
            <FileSpreadsheet className="h-5 w-5 text-teal-500 mt-0.5" />
            <div>
              <p className="font-medium text-foreground text-sm">Export CSV</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Spreadsheet-friendly catalog
              </p>
            </div>
          </button>
        </div>
      </section>

      {/* IMDb connection */}
      <section className="rounded-xl border border-border bg-card p-6">
        <h3 className="font-semibold text-foreground flex items-center gap-2">
          <KeyRound className="h-5 w-5 text-teal-500" /> IMDb connection
        </h3>
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 mb-4">
          IMDb only answers requests that carry a browser token. It is needed to
          import titles and to load series seasons and episodes.
        </p>
        <ImdbCredentialsPanel />
      </section>

      {/* Tags */}
      <section className="rounded-xl border border-border bg-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="font-semibold text-foreground flex items-center gap-2">
              <Shapes className="h-5 w-5 text-teal-500" /> Tags
            </h3>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-1">
              Free-form labels for organizing your collection (watch order, box
              sets, seasonal picks…).
            </p>
          </div>
          <button
            onClick={() => {
              setEditingTag("new");
              setTagForm({ name: "" });
            }}
            className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-3 py-1.5 text-sm font-medium"
            {...ro}
          >
            <Plus className="h-4 w-4" /> New Tag
          </button>
        </div>
        <div className="flex flex-wrap gap-2">
          {db.tags.map((t) => {
            const count = db.media.filter((m) =>
              (m.tag_ids || []).includes(t.id),
            ).length;
            return (
              <span
                key={t.id}
                className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 dark:bg-slate-700/40 pl-3 pr-1 py-1 text-xs font-medium text-slate-700 dark:text-slate-300 ring-1 ring-inset ring-slate-300 dark:ring-slate-600"
              >
                #{t.name}
                <Link
                  to={`/catalog?tag=${t.id}`}
                  className="text-teal-600 dark:text-teal-400 hover:underline tabular-nums"
                >
                  {count}
                </Link>
                <button
                  onClick={() => {
                    setEditingTag(t);
                    setTagForm({ name: t.name });
                  }}
                  className="p-0.5 text-slate-400 hover:text-teal-500 rounded"
                  title="Rename tag"
                  {...ro}
                >
                  <Pencil className="h-3 w-3" />
                </button>
                <button
                  onClick={() => removeTag(t)}
                  className="p-0.5 text-slate-400 hover:text-rose-500 rounded"
                  title="Delete tag"
                  {...ro}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </span>
            );
          })}
          {db.tags.length === 0 && (
            <p className="text-sm text-slate-400">No tags yet.</p>
          )}
        </div>
      </section>

      {/* Offline copy */}
      <section className="rounded-xl border border-border bg-card p-6">
        <h3 className="font-semibold text-foreground flex items-center gap-2 mb-1">
          <HardDriveDownload className="h-5 w-5 text-teal-500" /> Offline copy
        </h3>
        <p className="text-sm text-slate-500 dark:text-slate-400 mb-3">
          A read-only copy of your catalog is kept in this browser. When the
          backend is not reachable the app opens it so you can still browse.
          It refreshes by itself while you are connected.
        </p>
        {storedMeta ? (
          <dl className="mb-4 grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1 text-sm">
            <div className="flex gap-2">
              <dt className="text-slate-500 dark:text-slate-400">
                Last synced
              </dt>
              <dd className="text-foreground">
                {formatSynced(storedMeta.synced_at)}
              </dd>
            </div>
            <div className="flex gap-2">
              <dt className="text-slate-500 dark:text-slate-400">Stored</dt>
              <dd className="text-foreground">
                {storedMeta.counts?.media ?? 0} titles,{" "}
                {storedMeta.counts?.genres ?? 0} genres,{" "}
                {storedMeta.counts?.persons ?? 0} persons,{" "}
                {storedMeta.counts?.hard_drives ?? 0} drives,{" "}
                {storedMeta.counts?.tags ?? 0} tags
              </dd>
            </div>
          </dl>
        ) : (
          <p className="mb-4 text-sm text-slate-500 dark:text-slate-400">
            No offline copy yet. Connect to the backend once to create one.
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            onClick={onSyncLocal}
            disabled={syncing || mode !== "api"}
            title={
              mode !== "api" ? "Needs the backend (log in first)" : undefined
            }
            className="inline-flex items-center gap-2 rounded-lg border border-border px-4 py-2 text-sm font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <RefreshCw className={`h-4 w-4 ${syncing ? "animate-spin" : ""}`} />
            {syncing ? "Refreshing…" : "Refresh now"}
          </button>
          <button
            onClick={onClearCopy}
            disabled={!storedMeta}
            className="inline-flex items-center gap-2 rounded-lg border border-rose-300 dark:border-rose-700 text-rose-600 dark:text-rose-400 px-4 py-2 text-sm font-medium hover:bg-rose-50 dark:hover:bg-rose-800/30 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Trash2 className="h-4 w-4" /> Clear offline copy
          </button>
        </div>
      </section>

      {editingTag && (
        <Modal
          title={editingTag === "new" ? "New Tag" : "Rename Tag"}
          onClose={() => setEditingTag(null)}
        >
          <form onSubmit={submitTag} className="space-y-4">
            <Field label="Tag name (letters, numbers, spaces)">
              <input
                value={tagForm.name}
                onChange={(e) => setTagForm({ name: e.target.value })}
                placeholder="e.g. christmas"
                required
                className="input"
                autoFocus
              />
            </Field>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingTag(null)}
                className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium"
              >
                Save
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
