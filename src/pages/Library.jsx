import React, { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  HardDrive,
  Plus,
  Trash2,
  Pencil,
  RefreshCw,
  FolderOpen,
} from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { formatFileSize } from "@/lib/store";
import { DriveSetupDialog } from "@/components/DriveSetupDialog";
import { DriveScan } from "@/components/DriveScan";
import { MatchQueue } from "@/components/MatchQueue";
import { RenameFolders } from "@/components/RenameFolders";
import { Modal, Field } from "./Genres";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "drives", label: "Drives" },
  { id: "scan", label: "Scan" },
  { id: "queue", label: "Queue" },
  { id: "rename", label: "Rename" },
];

const action =
  "inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50";

export default function Library() {
  const [params, setParams] = useSearchParams();
  const wanted = params.get("tab");
  const tab = TABS.some((t) => t.id === wanted) ? wanted : "drives";
  const setTab = (id) => setParams({ tab: id }, { replace: true });
  return (
    <div className="space-y-5">
      <div className="flex gap-1 border-b border-border">
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={cn(
              "px-4 py-2 text-sm font-medium border-b-2 -mb-px",
              tab === t.id
                ? "border-teal-500 text-teal-600 dark:text-teal-400"
                : "border-transparent text-slate-500",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "drives" && <Drives />}
      {tab === "scan" && <DriveScan />}
      {tab === "queue" && <MatchQueue />}
      {tab === "rename" && <RenameFolders />}
    </div>
  );
}

function Drives() {
  const { db, refreshDrives, updateHardDrive, deleteHardDrive } = useStore();
  const { readOnly, ro } = useReadOnly();
  const [setup, setSetup] = useState(null); // "new" or a drive
  const [renaming, setRenaming] = useState(null); // {id, label, name}
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const run = async (task) => {
    setBusy(true);
    setError("");
    try {
      await task();
      return true;
    } catch (err) {
      const label = [].concat(err.payload?.label || []).join(" ");
      setError(label || err.message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const filesOn = (id) =>
    db.media.reduce(
      (n, m) =>
        n + (m.files || []).filter((f) => f.hard_drive_id === id).length,
      0,
    );
  const titlesOn = (id) =>
    db.media.filter((m) => (m.files || []).some((f) => f.hard_drive_id === id))
      .length;

  const remove = (drive) => {
    const count = filesOn(drive.id);
    if (
      confirm(
        `Remove ${drive.label}? Nothing on the disk changes.` +
          (count
            ? ` ${count} file record(s) will no longer name a drive.`
            : ""),
      )
    )
      run(() => deleteHardDrive(drive.id));
  };

  const rename = async (e) => {
    e.preventDefault();
    const saved = await run(() => updateHardDrive(renaming.id, renaming));
    if (saved) setRenaming(null);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <p className="mr-auto text-sm text-slate-500 dark:text-slate-400">
          {readOnly
            ? "Offline: showing the drives as last saved."
            : "A drive is recognised by its disk serial number, whatever letter Windows gives it."}
        </p>
        <button
          onClick={() => run(refreshDrives)}
          className={action}
          {...ro}
          disabled={readOnly || busy}
        >
          <RefreshCw className="h-4 w-4" /> Check connections
        </button>
        <button
          onClick={() => setSetup("new")}
          className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-3 py-2 text-sm font-medium disabled:opacity-50"
          {...ro}
        >
          <Plus className="h-4 w-4" /> Add drive
        </button>
      </div>

      {error && (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      )}

      {db.hardDrives.length === 0 && (
        <div className="rounded-xl border border-dashed border-border py-12 text-center text-slate-400">
          <HardDrive className="h-8 w-8 mx-auto mb-2" />
          No drives yet.
        </div>
      )}

      {db.hardDrives.map((h) => {
        const setUp = !!h.volume_serial;
        const status = !setUp
          ? "Not set up"
          : readOnly
            ? "Unknown while offline"
            : h.is_connected
              ? "Connected"
              : "Not connected";
        const gb = (value) => formatFileSize((value || 0) * 1024 ** 3);
        return (
          <div
            key={h.id}
            className="rounded-xl border border-border bg-card p-4"
          >
            <div className="flex flex-wrap items-center gap-3">
              <span
                className={cn(
                  "h-2.5 w-2.5 rounded-full",
                  status === "Connected"
                    ? "bg-emerald-500"
                    : "bg-slate-300 dark:bg-slate-600",
                )}
              />
              <Link
                to={`/hard-drive/${h.id}`}
                className="font-semibold text-foreground hover:text-teal-600"
              >
                {h.label}
              </Link>
              <span className="text-sm text-slate-500 truncate">{h.name}</span>
              <span className="text-xs text-slate-500 dark:text-slate-400">
                {status}
              </span>
              <div className="ml-auto flex gap-1.5">
                <button onClick={() => setSetup(h)} className={action} {...ro}>
                  <FolderOpen className="h-4 w-4" />
                  {setUp ? "Change folder" : "Connect to folder"}
                </button>
                <button
                  onClick={() =>
                    setRenaming({ id: h.id, label: h.label, name: h.name })
                  }
                  aria-label={`Rename ${h.label}`}
                  className={action}
                  {...ro}
                >
                  <Pencil className="h-4 w-4" />
                </button>
                <button
                  onClick={() => remove(h)}
                  aria-label={`Remove ${h.label}`}
                  className={action}
                  {...ro}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
            <p className="mt-2 text-xs text-slate-400 dark:text-slate-500">
              {h.mount_path && !readOnly && (
                <span className="font-mono">{h.mount_path} · </span>
              )}
              {setUp &&
                `${h.volume_label || "(no name)"}, serial ${h.volume_serial}, folder /${h.library_root} · `}
              {setUp &&
                `${gb(h.free_size_gb)} free of ${gb(h.total_size_gb)} · `}
              {titlesOn(h.id)} titles, {filesOn(h.id)} files
              {h.waiting_files > 0 &&
                `, ${h.waiting_files} scanned files not linked to a title yet`}
            </p>
          </div>
        );
      })}

      {setup && (
        <DriveSetupDialog
          drive={setup === "new" ? null : setup}
          onClose={() => setSetup(null)}
        />
      )}

      {renaming && (
        <Modal title="Rename drive" onClose={() => setRenaming(null)}>
          <form onSubmit={rename} className="space-y-4">
            <Field label="Label">
              <input
                value={renaming.label}
                onChange={(e) =>
                  setRenaming({ ...renaming, label: e.target.value })
                }
                required
                maxLength={50}
                className="input"
              />
            </Field>
            <Field label="Description">
              <input
                value={renaming.name}
                onChange={(e) =>
                  setRenaming({ ...renaming, name: e.target.value })
                }
                maxLength={200}
                className="input"
              />
            </Field>
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busy}
                className="rounded-lg bg-teal-600 text-white px-4 py-2 text-sm font-medium"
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
