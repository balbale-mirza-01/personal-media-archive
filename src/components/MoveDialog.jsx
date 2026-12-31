import React, { useState } from "react";
import { useStore } from "@/lib/StoreContext";
import { Modal, Field } from "@/pages/Genres";

/** Mark the files of these titles to be moved to another drive. */
export function MoveDialog({ ids, onClose, onDone }) {
  const { db, planMove } = useStore();
  const [drive, setDrive] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const planned = db.media.some(
    (m) => ids.includes(m.id) && (m.files || []).some((f) => f.move_to),
  );

  const run = async (target) => {
    setBusy(true);
    setError("");
    try {
      const res = await planMove(ids, target);
      if (target) {
        const parts = [`${res.planned} file(s) marked to move.`];
        if (res.already) parts.push(`${res.already} already on that drive.`);
        if (res.skipped)
          parts.push(
            `${res.skipped} skipped (missing, to delete, or with no drive).`,
          );
        alert(parts.join(" "));
      }
      onDone?.();
      onClose();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  return (
    <Modal
      title={ids.length > 1 ? `Move ${ids.length} titles` : "Move to a drive"}
      onClose={onClose}
    >
      <div className="space-y-4">
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Nothing is moved now. The files are marked, you move them yourself,
          and a scan of the target drive updates their records.
        </p>
        <Field label="Target drive">
          <select
            value={drive}
            onChange={(e) => setDrive(e.target.value)}
            className="input"
          >
            <option value="">Choose a drive…</option>
            {db.hardDrives.map((h) => (
              <option key={h.id} value={h.id}>
                {h.label} — {h.name}
              </option>
            ))}
          </select>
        </Field>
        {error && <p className="text-sm text-rose-600">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {planned && (
            <button
              type="button"
              onClick={() => run(null)}
              disabled={busy}
              className="mr-auto rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
            >
              Cancel planned move
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
          >
            Close
          </button>
          <button
            type="button"
            onClick={() => run(drive)}
            disabled={!drive || busy}
            className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
          >
            Mark to move
          </button>
        </div>
      </div>
    </Modal>
  );
}
