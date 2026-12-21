import React, { useEffect, useRef, useState } from "react";
import {
  Upload,
  RefreshCw,
  HardDrive,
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
import { formatFileSize, driveUsedSpace } from "@/lib/store";

export default function Settings() {
  const {
    db,
    mode,
    snapshotMeta,
    syncLocalFromBackend,
    clearOfflineCopy,
    importData,
    addHardDrive,
    updateHardDrive,
    deleteHardDrive,
    addTag,
    updateTag,
    deleteTag,
  } = useStore();
  const { ro } = useReadOnly();
  const fileRef = useRef(null);
  const [msg, setMsg] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const [editingHd, setEditingHd] = useState(null); // 'new' or hd object
  const [hdForm, setHdForm] = useState({
    label: "",
    name: "",
    is_connected: true,
    total_space: "",
  });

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

  const onImport = (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const data = JSON.parse(reader.result);
        importData(data);
        flash("Catalog imported successfully.");
      } catch {
        flash("Import failed: invalid JSON file.", "error");
      }
    };
    reader.readAsText(file);
    e.target.value = "";
  };

  const download = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  };

  const openNewHd = () => {
    setHdForm({ label: "", name: "", is_connected: true, total_space: "" });
    setEditingHd("new");
  };
  const openEditHd = (h) => {
    setHdForm({ ...h, total_space: h.total_space || "" });
    setEditingHd(h.id);
  };

  const submitHd = (e) => {
    e.preventDefault();
    const payload = {
      label: hdForm.label,
      name: hdForm.name,
      is_connected: !!hdForm.is_connected,
      total_space: hdForm.total_space === "" ? 0 : Number(hdForm.total_space),
    };
    if (editingHd === "new") addHardDrive(payload);
    else updateHardDrive(editingHd, payload);
    setEditingHd(null);
    flash("Hard drive saved.");
  };

  const totalSize = db.media.reduce(
    (sum, m) =>
      sum + (m.files || []).reduce((s, f) => s + (f.file_size || 0), 0),
    0,
  );
  const editingUsed =
    editingHd && editingHd !== "new" ? driveUsedSpace(db, editingHd) : 0;
  const editingFree = Math.max(
    0,
    (Number(hdForm.total_space) || 0) - editingUsed,
  );

  // ---- Tags management ----
  const [editingTag, setEditingTag] = useState(null); // 'new' or tag object
  const [tagForm, setTagForm] = useState({ name: "" });

  const submitTag = (e) => {
    e.preventDefault();
    const name = tagForm.name.trim().toLowerCase().replace(/\s+/g, "-");
    if (!name) return;
    if (editingTag === "new") {
      if (db.tags.some((t) => t.name === name)) {
        flash(`Tag "#${name}" already exists.`, "error");
        return;
      }
      addTag({ name });
      flash(`Tag "#${name}" created.`);
    } else {
      updateTag(editingTag.id, { name });
      flash(`Tag renamed to "#${name}".`);
    }
    setEditingTag(null);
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
          Export your full catalog or import a previous backup. Exports work
          offline too.
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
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
          <button
            onClick={() => fileRef.current?.click()}
            className="flex items-start gap-3 rounded-lg border border-border p-4 hover:border-teal-400 hover:bg-teal-50/30 dark:hover:bg-teal-500/5 transition-colors text-left"
            {...ro}
          >
            <Upload className="h-5 w-5 text-teal-500 mt-0.5" />
            <div>
              <p className="font-medium text-foreground text-sm">Import JSON</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Restore from a backup file
              </p>
            </div>
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".json"
            onChange={onImport}
            className="hidden"
          />
        </div>
      </section>

      {/* Hard drives */}
      <section className="rounded-xl border border-border bg-card p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="font-semibold text-foreground flex items-center gap-2">
              <HardDrive className="h-5 w-5 text-teal-500" /> Hard Drives
            </h3>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-0.5">
              {db.hardDrives.length} drives · {formatFileSize(totalSize)}{" "}
              tracked
            </p>
          </div>
          <button
            onClick={openNewHd}
            className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400"
            {...ro}
          >
            <Plus className="h-4 w-4" /> Add Drive
          </button>
        </div>
        <div className="space-y-2">
          {db.hardDrives.map((h) => {
            const titles = db.media.filter((m) =>
              (m.files || []).some((f) => f.hard_drive_id === h.id),
            ).length;
            const used = driveUsedSpace(db, h.id);
            const free = Math.max(0, (h.total_space || 0) - used);
            const usedPct = h.total_space
              ? Math.round((used / h.total_space) * 100)
              : 0;
            return (
              <div
                key={h.id}
                className="rounded-lg border border-border p-3 hover:border-teal-400 transition-colors"
              >
                <div className="flex items-center gap-3">
                  <span
                    className={`h-2.5 w-2.5 rounded-full ${h.is_connected ? "bg-emerald-500" : "bg-slate-300 dark:bg-slate-600"}`}
                  />
                  <Link to={`/hard-drive/${h.id}`} className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="rounded-full bg-blue-100 text-blue-800 dark:bg-blue-500/15 dark:text-blue-300 ring-1 ring-inset ring-blue-600/20 px-2.5 py-0.5 text-xs font-medium hover:opacity-80">
                        {h.label}
                      </span>
                      <span className="text-sm text-foreground truncate">
                        {h.name}
                      </span>
                    </div>
                    <p className="text-xs text-slate-400 dark:text-slate-500 mt-0.5">
                      {titles} titles · {formatFileSize(h.total_space)} total ·{" "}
                      {formatFileSize(free)} free
                    </p>
                  </Link>
                  <button
                    onClick={() =>
                      updateHardDrive(h.id, { is_connected: !h.is_connected })
                    }
                    {...ro}
                    className="text-xs text-teal-600 dark:text-teal-400 hover:underline whitespace-nowrap"
                  >
                    {h.is_connected ? "Disconnect" : "Connect"}
                  </button>
                  <button
                    onClick={() => openEditHd(h)}
                    className="p-1.5 text-slate-400 hover:text-teal-500 rounded"
                    title="Edit"
                    {...ro}
                  >
                    <Pencil className="h-4 w-4" />
                  </button>
                  <button
                    onClick={() =>
                      confirm(`Delete ${h.label}?`) && deleteHardDrive(h.id)
                    }
                    className="p-1.5 text-slate-400 hover:text-rose-500 rounded"
                    {...ro}
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
                {h.total_space > 0 && (
                  <div className="mt-2 ml-5">
                    <div className="h-1.5 w-full rounded-full bg-slate-100 dark:bg-slate-700/60 overflow-hidden">
                      <div
                        className="h-full rounded-full bg-teal-500"
                        style={{ width: `${usedPct}%` }}
                      />
                    </div>
                  </div>
                )}
              </div>
            );
          })}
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

      {editingHd && (
        <Modal
          title={editingHd === "new" ? "Add Hard Drive" : "Edit Hard Drive"}
          onClose={() => setEditingHd(null)}
        >
          <form onSubmit={submitHd} className="space-y-4">
            <Field label="Label">
              <input
                value={hdForm.label}
                onChange={(e) =>
                  setHdForm({ ...hdForm, label: e.target.value })
                }
                placeholder="HDD3"
                required
                className="input"
              />
            </Field>
            <Field label="Name">
              <input
                value={hdForm.name}
                onChange={(e) => setHdForm({ ...hdForm, name: e.target.value })}
                placeholder="Seagate 8TB"
                required
                className="input"
              />
            </Field>
            <Field label="Total Space (bytes)">
              <input
                type="number"
                value={hdForm.total_space}
                onChange={(e) =>
                  setHdForm({ ...hdForm, total_space: e.target.value })
                }
                placeholder="4000000000000"
                className="input"
              />
            </Field>
            <div className="rounded-lg bg-slate-50 dark:bg-slate-800/40 p-3 text-xs text-slate-500 dark:text-slate-400">
              Auto-calculated:{" "}
              <b className="text-foreground">{formatFileSize(editingUsed)}</b>{" "}
              used ·{" "}
              <b className="text-foreground">{formatFileSize(editingFree)}</b>{" "}
              free
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={hdForm.is_connected}
                onChange={(e) =>
                  setHdForm({ ...hdForm, is_connected: e.target.checked })
                }
                className="rounded"
              />
              Currently connected
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setEditingHd(null)}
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
