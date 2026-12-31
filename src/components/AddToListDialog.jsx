import React, { useState } from "react";
import { useStore } from "@/lib/StoreContext";
import { Modal, Field } from "@/pages/Genres";

/** Put the selected titles on one watchlist. */
export function AddToListDialog({ ids, onClose, onDone }) {
  const { db, addWatchlist, addToWatchlist } = useStore();
  const [list, setList] = useState(db.watchlists[0]?.id || "new");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      let target = list;
      if (list === "new") {
        target = (await addWatchlist(name)).id;
        setList(target); // a second try must not make a second list
      }
      const { added } = await addToWatchlist(target, ids);
      const rest = ids.length - added;
      alert(
        `${added} title(s) added.${rest ? ` ${rest} already on the list.` : ""}`,
      );
      onDone();
      onClose();
    } catch (err) {
      setError([].concat(err.payload?.name || err.message).join(" "));
      setBusy(false);
    }
  };

  return (
    <Modal title={`Add ${ids.length} to a watchlist`} onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        <Field label="List">
          <select
            aria-label="List"
            value={list}
            onChange={(e) => setList(e.target.value)}
            className="input"
          >
            {db.watchlists.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name}
              </option>
            ))}
            <option value="new">New list…</option>
          </select>
        </Field>
        {list === "new" && (
          <Field label="Name">
            <input
              autoFocus
              required
              maxLength={60}
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="input"
            />
          </Field>
        )}
        {error && <p className="text-sm text-rose-600">{error}</p>}
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy}
            className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
          >
            Add
          </button>
        </div>
      </form>
    </Modal>
  );
}
