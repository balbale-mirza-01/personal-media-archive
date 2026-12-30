import React, { useState, useRef, useEffect } from "react";
import { Link } from "react-router-dom";
import { Bookmark, ChevronDown, Check } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { cn } from "@/lib/utils";

// Put a title on a list or take it off. A watched title put on a list is
// wanted again, so it goes back to unwatched.
// Each change sends all of a title's lists, so only one may be on its way.
function useToggle(media) {
  const { updateMedia } = useStore();
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const toggle = async (listId) => {
    if (running.current) return;
    const entries = media.watchlist_entries || [];
    const on = entries.some((e) => e.watchlist === listId);
    running.current = true;
    setBusy(true);
    try {
      await updateMedia(media.id, {
        watchlist_entries: on
          ? entries.filter((e) => e.watchlist !== listId)
          : [...entries, { watchlist: listId, added_at: null }],
        ...(!on && media.watch_status === "watched"
          ? { watch_status: "unwatched" }
          : {}),
      });
    } catch (err) {
      alert(`Watchlists not saved. ${err.message}`);
    } finally {
      running.current = false;
      setBusy(false);
    }
  };
  return [toggle, busy];
}

const isOn = (media, listId) =>
  (media.watchlist_entries || []).some((e) => e.watchlist === listId);

/** Every list as a button, pressed when the title is on it. */
export function WatchlistToggles({ media }) {
  const { db } = useStore();
  const { ro } = useReadOnly();
  const [toggle, busy] = useToggle(media);
  if (!db.watchlists.length)
    return (
      <Link to="/watchlist" className="text-sm text-teal-600 hover:underline">
        Create a list on the Watchlist page
      </Link>
    );
  return (
    <div className="flex flex-wrap gap-2">
      {db.watchlists.map((w) => {
        const on = isOn(media, w.id);
        return (
          <button
            key={w.id}
            type="button"
            aria-pressed={on}
            onClick={() => toggle(w.id)}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium border transition-colors",
              on
                ? "bg-teal-600 border-teal-600 text-white"
                : "border-border text-slate-600 dark:text-slate-300 hover:border-teal-400",
            )}
            {...ro}
            disabled={busy || ro.disabled}
          >
            {on && <Check className="h-3 w-3" />}
            {w.name}
          </button>
        );
      })}
    </div>
  );
}

export function WatchlistAddButton({ media }) {
  const { db } = useStore();
  const { ro } = useReadOnly();
  const [toggle, busy] = useToggle(media);
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  const onList =
    !!media.watchlist_entries?.length && media.watch_status !== "watched";

  useEffect(() => {
    const handler = (e) => {
      if (ref.current && !ref.current.contains(e.target)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        className={cn(
          "inline-flex items-center gap-1.5 text-sm transition-colors",
          onList
            ? "text-teal-600 dark:text-teal-400"
            : "text-slate-400 hover:text-teal-500",
        )}
        {...ro}
      >
        <Bookmark
          className={cn("h-4 w-4", onList && "fill-teal-500 text-teal-500")}
        />
        {onList ? "On Watchlist" : "Add to Watchlist"}
        <ChevronDown className="h-3.5 w-3.5" />
      </button>
      {open && (
        <div className="absolute left-0 sm:left-auto sm:right-0 top-8 z-20 w-56 max-h-72 overflow-y-auto rounded-xl border border-border bg-card shadow-lg py-1">
          {db.watchlists.map((w) => {
            const on = isOn(media, w.id);
            return (
              <button
                key={w.id}
                onClick={() => toggle(w.id)}
                disabled={busy}
                aria-pressed={on}
                className="flex w-full items-center justify-between gap-2 px-3 py-2 text-sm text-left text-foreground hover:bg-slate-50 dark:hover:bg-slate-800/50"
              >
                <span className="truncate">{w.name}</span>
                {on && <Check className="h-4 w-4 shrink-0 text-teal-500" />}
              </button>
            );
          })}
          <div className="my-1 border-t border-border" />
          <Link
            to="/watchlist"
            className="block px-3 py-2 text-sm text-slate-500 hover:text-teal-500"
          >
            Manage lists…
          </Link>
        </div>
      )}
    </div>
  );
}
