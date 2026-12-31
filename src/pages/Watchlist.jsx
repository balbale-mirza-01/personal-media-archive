import React, { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Film,
  Tv,
  Trash2,
  Pencil,
  Plus,
  ArrowUpDown,
  Bookmark,
} from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { PasteListDialog } from "@/components/PasteListDialog";
import { Modal, Field } from "@/pages/Genres";
import { RatingPill } from "@/components/Stars";
import {
  WatchlistBadges,
  AvailabilityBadge,
  StatusBadge,
  MpaBadge,
} from "@/components/Badge";
import { cn } from "@/lib/utils";

const SORTS = [
  { value: "added_desc", label: "Newest first" },
  { value: "added_asc", label: "Oldest first" },
  { value: "imdb_desc", label: "IMDb rating ↓" },
  { value: "personal_desc", label: "My rating ↓" },
  { value: "title_asc", label: "Title A–Z" },
  { value: "year_desc", label: "Year ↓" },
];

const today = () => new Date().toISOString().slice(0, 10);

// When the title was put on this list; across all lists, the latest.
const addedAt = (m, listId) =>
  (m.watchlist_entries || [])
    .filter((e) => !listId || e.watchlist === listId)
    .map((e) => e.added_at || "")
    .sort()
    .pop() || "";

export default function Watchlist() {
  const { db, updateMedia, deleteWatchlist } = useStore();
  const { ro } = useReadOnly();
  // The chosen list and the toggle are in the address, so "Back" restores them.
  const [params, setParams] = useSearchParams();
  const list = db.watchlists.find((w) => w.id === params.get("list")) || null;
  const listId = list?.id || null;
  const showWatched = params.get("watched") === "1";
  const setParam = (key, value) =>
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        if (value) next.set(key, value);
        else next.delete(key);
        return next;
      },
      { replace: true },
    );
  const [sort, setSort] = useState("added_desc");
  const [adding, setAdding] = useState(false);
  const [editEntry, setEditEntry] = useState(null);
  const [naming, setNaming] = useState(null); // "new", a list, or null
  const [pasting, setPasting] = useState(null); // {listId, text} or null

  const onList = useMemo(
    () =>
      db.media.filter(
        (m) =>
          m.watchlist_entries?.length &&
          (showWatched || m.watch_status !== "watched"),
      ),
    [db.media, showWatched],
  );
  const on = (m, id) => m.watchlist_entries.some((e) => e.watchlist === id);

  const items = useMemo(() => {
    const sorted = listId
      ? onList.filter((m) => on(m, listId))
      : [...onList];
    const by = {
      added_desc: (a, b) =>
        addedAt(b, listId).localeCompare(addedAt(a, listId)),
      added_asc: (a, b) =>
        addedAt(a, listId).localeCompare(addedAt(b, listId)),
      imdb_desc: (a, b) => (b.imdb_rating || 0) - (a.imdb_rating || 0),
      personal_desc: (a, b) =>
        (b.personal_rating || 0) - (a.personal_rating || 0),
      title_asc: (a, b) =>
        (a.title_english || "").localeCompare(b.title_english || ""),
      year_desc: (a, b) => (b.release_year || 0) - (a.release_year || 0),
    };
    return sorted.sort(by[sort]);
  }, [onList, listId, sort]);

  const remove = (m) => {
    const from = list ? `"${list.name}"` : "all your lists";
    if (confirm(`Remove "${m.title_english}" from ${from}?`)) {
      updateMedia(m.id, {
        watchlist_entries: list
          ? m.watchlist_entries.filter((e) => e.watchlist !== list.id)
          : [],
      });
    }
  };

  const removeList = async () => {
    if (
      !confirm(
        `Delete the list "${list.name}"? Its titles stay in your catalog.`,
      )
    )
      return;
    try {
      await deleteWatchlist(list.id);
      setParam("list", "");
    } catch (err) {
      alert(`List not deleted. ${err.message}`);
    }
  };

  const tabs = [
    { id: null, name: "All", count: onList.length },
    ...db.watchlists.map((w) => ({
      id: w.id,
      name: w.name,
      count: onList.filter((m) => on(m, w.id)).length,
    })),
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-foreground flex items-center gap-2">
            <Bookmark className="h-5 w-5 text-teal-500" /> My Watchlists
          </h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {items.length} title(s){showWatched ? "" : " queued to watch"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              className="rounded"
              checked={showWatched}
              onChange={(e) => setParam("watched", e.target.checked ? "1" : "")}
            />
            Show watched
          </label>
          <div className="relative">
            <ArrowUpDown className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400 pointer-events-none" />
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value)}
              className="rounded-xl border border-border bg-card pl-9 pr-8 py-2.5 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-teal-500/40"
            >
              {SORTS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          <button
            onClick={() => setPasting({ listId, text: "" })}
            title={ro.title}
            disabled={!db.watchlists.length || ro.disabled}
            className="inline-flex items-center gap-2 rounded-xl border border-border px-3.5 py-2.5 text-sm font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50"
          >
            Add from text
          </button>
          <button
            onClick={() => setAdding(true)}
            className="inline-flex items-center gap-2 rounded-xl bg-teal-600 hover:bg-teal-700 text-white px-4 py-2.5 text-sm font-medium"
            {...ro}
          >
            <Plus className="h-4 w-4" /> Add to Watchlist
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {tabs.map((t) => (
          <button
            key={t.id || "all"}
            onClick={() => setParam("list", t.id)}
            className={cn(
              "rounded-full px-3.5 py-1.5 text-sm font-medium border transition-colors",
              listId === t.id
                ? "bg-teal-600 border-teal-600 text-white"
                : "border-border text-slate-600 dark:text-slate-300 hover:border-teal-400",
            )}
          >
            {t.name}{" "}
            <span
              className={cn(
                "ml-1 text-xs",
                listId === t.id ? "text-teal-100" : "text-slate-400",
              )}
            >
              {t.count}
            </span>
          </button>
        ))}
        <button
          onClick={() => setNaming("new")}
          className="inline-flex items-center gap-1 rounded-full px-3.5 py-1.5 text-sm font-medium border border-dashed border-border text-slate-600 dark:text-slate-300 hover:border-teal-400"
          {...ro}
        >
          <Plus className="h-3.5 w-3.5" /> New list
        </button>
        {list && (
          <span className="flex items-center gap-3 ml-auto text-sm">
            <button
              onClick={() => setNaming(list)}
              className="inline-flex items-center gap-1 text-slate-500 hover:text-teal-500"
              {...ro}
            >
              <Pencil className="h-3.5 w-3.5" /> Rename list
            </button>
            <button
              onClick={removeList}
              className="inline-flex items-center gap-1 text-slate-500 hover:text-rose-500"
              {...ro}
            >
              <Trash2 className="h-3.5 w-3.5" /> Delete list
            </button>
          </span>
        )}
      </div>

      {items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-16 text-center">
          <Bookmark className="h-8 w-8 text-slate-300 dark:text-slate-600 mx-auto mb-2" />
          <p className="text-slate-400 dark:text-slate-500">
            No titles here yet.
          </p>
        </div>
      ) : (
        <div className="rounded-xl border border-border bg-card divide-y divide-border overflow-hidden">
          {items.map((m) => (
            <div
              key={m.id}
              className="flex items-center gap-3 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-800/40 transition-colors"
            >
              <Link
                to={`/media/${m.id}`}
                className="flex items-center gap-3 flex-1 min-w-0"
              >
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-slate-100 dark:bg-slate-700/50 text-slate-500 dark:text-slate-400">
                  {m.type === "series" ? (
                    <Tv className="h-5 w-5" />
                  ) : (
                    <Film className="h-5 w-5" />
                  )}
                </span>
                <div className="min-w-0">
                  <p className="font-medium text-foreground truncate hover:text-teal-600 dark:hover:text-teal-400">
                    {m.title_english}
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {m.release_year} · added {addedAt(m, listId) || "—"}
                  </p>
                </div>
              </Link>
              <div className="hidden sm:flex items-center gap-1.5">
                <WatchlistBadges media={m} link={false} />
                <AvailabilityBadge media={m} link={false} />
                <StatusBadge status={m.watch_status} />
                <MpaBadge mpa={m.mpa_rating} />
              </div>
              <RatingPill
                value={m.imdb_rating}
                className="hidden md:inline-flex"
              />
              <div className="flex items-center gap-1">
                <button
                  onClick={() => setEditEntry(m)}
                  className="p-1.5 text-slate-400 hover:text-teal-500 rounded"
                  title="Edit entry"
                  {...ro}
                >
                  <Pencil className="h-4 w-4" />
                </button>
                <button
                  onClick={() => remove(m)}
                  className="p-1.5 text-slate-400 hover:text-rose-500 rounded"
                  title="Remove from watchlist"
                  {...ro}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {naming && (
        <ListNameModal
          list={naming === "new" ? null : naming}
          onSaved={(id, text) => {
            setParam("list", id);
            if (text?.trim()) setPasting({ listId: id, text });
          }}
          onClose={() => setNaming(null)}
        />
      )}
      {pasting && (
        <PasteListDialog
          listId={pasting.listId}
          initialText={pasting.text}
          onClose={() => setPasting(null)}
        />
      )}
      {adding && (
        <AddWatchlistModal listId={listId} onClose={() => setAdding(false)} />
      )}
      {editEntry && (
        <EditEntryModal media={editEntry} onClose={() => setEditEntry(null)} />
      )}
    </div>
  );
}

function ListNameModal({ list, onSaved, onClose }) {
  const { addWatchlist, renameWatchlist } = useStore();
  const [name, setName] = useState(list?.name || "");
  const [titles, setTitles] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      if (list) await renameWatchlist(list.id, name);
      else onSaved((await addWatchlist(name)).id, titles);
      onClose();
    } catch (err) {
      setError([].concat(err.payload?.name || err.message).join(" "));
      setBusy(false);
    }
  };

  return (
    <Modal title={list ? "Rename list" : "New list"} onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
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
        {!list && (
          <Field label="Titles (optional, one title or IMDb id per line)">
            <textarea
              value={titles}
              onChange={(e) => setTitles(e.target.value)}
              rows={5}
              className="input font-mono"
              placeholder="You review the matches on the next screen"
            />
          </Field>
        )}
        {error && (
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
        )}
        <ModalButtons onClose={onClose} label="Save" disabled={busy} />
      </form>
    </Modal>
  );
}

function AddWatchlistModal({ listId, onClose }) {
  const { db, updateMedia } = useStore();
  const [list, setList] = useState(listId || db.watchlists[0]?.id || "");
  const [mediaId, setMediaId] = useState("");
  const [date, setDate] = useState(today());
  const on = (m) =>
    (m.watchlist_entries || []).some((e) => e.watchlist === list);
  // Not on this list yet, or watched and wanted again.
  const candidates = db.media.filter(
    (m) => !on(m) || m.watch_status === "watched",
  );
  const chosen = candidates.find((m) => m.id === mediaId) || candidates[0];

  const save = (e) => {
    e.preventDefault();
    updateMedia(chosen.id, {
      watchlist_entries: [
        ...(chosen.watchlist_entries || []).filter((x) => x.watchlist !== list),
        { watchlist: list, added_at: date },
      ],
      ...(chosen.watch_status === "watched"
        ? { watch_status: "unwatched" }
        : {}),
    });
    onClose();
  };

  return (
    <Modal title="Add to Watchlist" onClose={onClose}>
      {!db.watchlists.length ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Create a list first.
        </p>
      ) : (
        <form onSubmit={save} className="space-y-4">
          <Field label="List">
            <select
              value={list}
              onChange={(e) => setList(e.target.value)}
              className="input"
            >
              {db.watchlists.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name}
                </option>
              ))}
            </select>
          </Field>
          {chosen ? (
            <>
              <Field label="Title">
                <select
                  value={chosen.id}
                  onChange={(e) => setMediaId(e.target.value)}
                  className="input"
                >
                  {candidates.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.title_english} ({m.release_year})
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Date Added">
                <input
                  type="date"
                  required
                  value={date}
                  onChange={(e) => setDate(e.target.value)}
                  className="input"
                />
              </Field>
            </>
          ) : (
            <p className="text-sm text-slate-500 dark:text-slate-400">
              Every title is already on this list.
            </p>
          )}
          <ModalButtons onClose={onClose} label="Add" disabled={!chosen} />
        </form>
      )}
    </Modal>
  );
}

function EditEntryModal({ media, onClose }) {
  const { db, updateMedia } = useStore();
  const [entries, setEntries] = useState(media.watchlist_entries || []);
  const [notes, setNotes] = useState(media.notes || "");

  const toggle = (id) =>
    setEntries((now) =>
      now.some((e) => e.watchlist === id)
        ? now.filter((e) => e.watchlist !== id)
        : [...now, { watchlist: id, added_at: today() }],
    );
  const setDate = (id, added_at) =>
    setEntries((now) =>
      now.map((e) => (e.watchlist === id ? { ...e, added_at } : e)),
    );

  const save = (e) => {
    e.preventDefault();
    updateMedia(media.id, { watchlist_entries: entries, notes });
    onClose();
  };

  return (
    <Modal title="Edit Watchlist Entry" onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        <p className="text-sm font-medium text-foreground">
          {media.title_english}
        </p>
        <div className="space-y-2">
          {db.watchlists.map((w) => {
            const entry = entries.find((e) => e.watchlist === w.id);
            return (
              <div key={w.id} className="flex items-center gap-3">
                <label className="flex flex-1 min-w-0 items-center gap-2 text-sm text-foreground">
                  <input
                    type="checkbox"
                    className="rounded"
                    checked={!!entry}
                    onChange={() => toggle(w.id)}
                  />
                  <span className="truncate">{w.name}</span>
                </label>
                {entry && (
                  <input
                    type="date"
                    aria-label={`Added to ${w.name}`}
                    value={entry.added_at || ""}
                    onChange={(e) => setDate(w.id, e.target.value)}
                    className="input !w-40"
                  />
                )}
              </div>
            );
          })}
        </div>
        <Field label="Notes">
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            rows={3}
            className="input"
            placeholder="Optional notes…"
          />
        </Field>
        <ModalButtons onClose={onClose} label="Save" />
      </form>
    </Modal>
  );
}

function ModalButtons({ onClose, label, disabled }) {
  return (
    <div className="flex justify-end gap-2 pt-2">
      <button
        type="button"
        onClick={onClose}
        className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800"
      >
        Cancel
      </button>
      <button
        type="submit"
        disabled={disabled}
        className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
      >
        {label}
      </button>
    </div>
  );
}
