import React, { useCallback, useEffect, useState } from "react";
import { Folder, ArrowUp, Check, RefreshCw } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { driveApi } from "@/api/endpoints";
import { formatFileSize } from "@/lib/store";
import { Modal, Field } from "@/pages/Genres";

const button =
  "rounded-lg border border-border px-3 py-2 text-sm text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50";

// Choose a volume, then the folder holding Movies and Series. Without `drive`
// a new drive is added; with it, that drive is connected to the folder.
export function DriveSetupDialog({ drive, onClose }) {
  const { registerDrive, bindDrive } = useStore();
  const [volumes, setVolumes] = useState(null);
  const [serial, setSerial] = useState("");
  const [folder, setFolder] = useState(null); // result of browse
  const [label, setLabel] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const loadVolumes = useCallback(async () => {
    setError("");
    try {
      setVolumes(await driveApi.volumes());
    } catch (err) {
      setVolumes([]);
      setError(err.message);
    }
  }, []);
  useEffect(() => {
    loadVolumes();
  }, [loadVolumes]);

  const open = async (volumeSerial, path) => {
    setError("");
    try {
      setFolder(await driveApi.browse(volumeSerial, path));
    } catch (err) {
      setError(err.message);
    }
  };

  const chooseVolume = (v) => {
    setSerial(v.serial);
    setFolder(null);
    if (!drive && !label) setLabel(v.label);
    open(v.serial, "");
  };

  const save = async (e) => {
    e.preventDefault();
    if (
      drive?.volume_serial &&
      drive.volume_serial !== serial &&
      !confirm(
        `${drive.label} was set up on another disk (serial ${drive.volume_serial}). Use this disk instead?`,
      )
    )
      return;
    setBusy(true);
    setError("");
    const where = { volume_serial: serial, library_root: folder.path };
    try {
      if (drive) await bindDrive(drive.id, where);
      else await registerDrive({ label: label.trim(), name, ...where });
      onClose();
    } catch (err) {
      const fields = Object.values(err.payload || {}).flat().join(" ");
      setError(
        err.payload?.error || err.payload?.label ? fields : err.message,
      );
      setBusy(false);
    }
  };

  const ready = folder?.library_folders.length > 0 && (drive || label.trim());

  return (
    <Modal
      title={drive ? `Connect ${drive.label} to a folder` : "Add drive"}
      onClose={onClose}
    >
      <form
        onSubmit={save}
        className="space-y-4 max-h-[70vh] overflow-y-auto scrollbar-thin"
      >
        <div>
          <div className="flex items-center justify-between mb-1">
            <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
              1. Disk
            </span>
            <button
              type="button"
              onClick={loadVolumes}
              className="inline-flex items-center gap-1 text-xs text-teal-600 dark:text-teal-400 hover:underline"
            >
              <RefreshCw className="h-3 w-3" /> Look again
            </button>
          </div>
          {volumes === null && <p className="text-sm">Looking for disks…</p>}
          {volumes?.length === 0 && !error && (
            <p className="text-sm text-slate-400">No disks found.</p>
          )}
          <div className="space-y-1.5">
            {volumes?.map((v) => (
              <button
                key={`${v.serial}-${v.root}`}
                type="button"
                onClick={() => chooseVolume(v)}
                className={`w-full text-left ${button} ${serial === v.serial ? "!border-teal-500 bg-teal-50 dark:bg-teal-500/10" : ""}`}
              >
                <span className="font-mono">{v.root}</span>{" "}
                <b>{v.label || "(no name)"}</b>
                <span className="block text-xs text-slate-400">
                  {formatFileSize((v.total_size_gb || 0) * 1024 ** 3)} · serial{" "}
                  {v.serial}
                  {v.drives.length > 0 && ` · used by ${v.drives.join(", ")}`}
                </span>
              </button>
            ))}
          </div>
        </div>

        {folder && (
          <div>
            <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
              2. Folder that contains Movies and Series
            </span>
            <p className="my-1 text-sm font-mono break-all">
              {folder.full_path}
            </p>
            {folder.library_folders.length > 0 ? (
              <p className="flex items-center gap-1 text-xs text-emerald-600 dark:text-emerald-400">
                <Check className="h-3.5 w-3.5" /> Contains{" "}
                {folder.library_folders.join(" and ")}
              </p>
            ) : (
              <p className="text-xs text-amber-600 dark:text-amber-400">
                No Movies or Series folder here. Open the folder that has one.
              </p>
            )}
            <div className="mt-2 max-h-44 overflow-y-auto scrollbar-thin rounded-lg border border-border">
              {folder.parent !== null && (
                <button
                  type="button"
                  onClick={() => open(serial, folder.parent)}
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <ArrowUp className="h-4 w-4" /> Up one folder
                </button>
              )}
              {folder.folders.map((f) => (
                <button
                  key={f}
                  type="button"
                  onClick={() =>
                    open(serial, folder.path ? `${folder.path}/${f}` : f)
                  }
                  className="flex w-full items-center gap-2 px-3 py-1.5 text-sm text-left hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <Folder className="h-4 w-4 shrink-0 text-teal-500" /> {f}
                </button>
              ))}
            </div>
          </div>
        )}

        {!drive && folder && (
          <div className="grid grid-cols-2 gap-3">
            <Field label="3. Label (shown everywhere)">
              <input
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                placeholder="HDD1"
                maxLength={50}
                className="input"
              />
            </Field>
            <Field label="Description (optional)">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Seagate 4 TB"
                maxLength={200}
                className="input"
              />
            </Field>
          </div>
        )}

        {error && (
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
        )}

        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className={button}>
            Cancel
          </button>
          <button
            type="submit"
            disabled={!ready || busy}
            className="rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium disabled:opacity-50"
          >
            {drive ? "Connect" : "Add drive"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
