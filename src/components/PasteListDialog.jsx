import React, { useEffect, useRef, useState } from "react";
import { Loader2, X } from "lucide-react";
import { Badge } from "@/components/Badge";
import { useStore } from "@/lib/StoreContext";
import {
  choices,
  pastedLines,
  rowState,
  startChoice,
  toSave,
} from "@/lib/pasteList";

const STOP_SEARCH_AFTER = 3; // failures in a row: IMDb is refusing

/**
 * Add a pasted list of titles to a watchlist: match each line, let the user
 * review, then save. Nothing is stored before the last button.
 */
export function PasteListDialog({ listId, initialText = "", onClose }) {
  const { db, matchLine, addLines } = useStore();
  const [list, setList] = useState(listId || db.watchlists[0]?.id || "");
  const [text, setText] = useState(initialText);
  const [search, setSearch] = useState(true);
  const [rows, setRows] = useState(null);
  const [progress, setProgress] = useState(null); // {done, total} while matching
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const run = useRef(0); // a newer run or closing ends the loop
  const searchStopped = useRef(false);

  useEffect(() => () => void (run.current += 1), []);

  const match = async () => {
    const lines = pastedLines(text);
    if (!lines.length) return;
    const mine = ++run.current;
    searchStopped.current = false;
    setRows([]);
    setError("");
    setNote("");
    setProgress({ done: 0, total: lines.length });
    let searching = search;
    let failures = 0;
    for (const [i, line] of lines.entries()) {
      let row;
      try {
        row = await matchLine(line, searching && !searchStopped.current);
      } catch (err) {
        if (mine !== run.current) return;
        setError(`Matching stopped at "${line}". ${err.message}`);
        break;
      }
      if (mine !== run.current) return;
      failures = row.error ? failures + 1 : 0;
      if (searching && failures >= STOP_SEARCH_AFTER) {
        searching = false;
        setNote(
          "IMDb did not answer three times in a row, so the other lines were only looked up in your catalog.",
        );
      }
      setRows((now) => [
        ...now,
        { ...row, choice: startChoice(row), typedId: "" },
      ]);
      setProgress({ done: i + 1, total: lines.length });
    }
    setProgress(null);
  };

  // The rest of the lines are still looked up in the catalog.
  const stop = () => {
    searchStopped.current = true;
  };

  const change = (index, patch) =>
    setRows((now) =>
      now.map((r, i) => (i === index ? { ...r, ...patch } : r)),
    );

  const toAdd = (rows || []).map(toSave).filter(Boolean);
  const unchosen = (rows || []).filter(
    (r) => r.choice === "" && !r.typedId.trim(),
  ).length;

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const res = await addLines(list, toAdd);
      alert(
        `${res.added} title(s) added to the list. ${res.created} new in your catalog (no details fetched yet).`,
      );
      onClose();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const close = () => {
    if (rows?.length && !confirm("Close without adding these titles?")) return;
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-3">
      <div
        role="dialog"
        aria-label="Add titles from text"
        className="flex max-h-[90vh] w-full max-w-3xl flex-col rounded-2xl border border-border bg-card shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <h3 className="font-semibold text-foreground">Add titles from text</h3>
          <button onClick={close} aria-label="Close">
            <X className="h-4 w-4 text-slate-400" />
          </button>
        </div>
        <div className="space-y-4 overflow-y-auto p-5 scrollbar-thin">
          <label className="block">
            <span className="mb-1 block text-xs font-medium text-slate-500">
              List
            </span>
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
          </label>

          {!rows ? (
            <>
              <label className="block">
                <span className="mb-1 block text-xs font-medium text-slate-500">
                  One title or IMDb id per line
                </span>
                <textarea
                  autoFocus
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  rows={10}
                  placeholder={
                    "Heat (1995)\nAlien 1979\ntt0133093\nBreaking Bad"
                  }
                  className="input font-mono"
                />
              </label>
              <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={search}
                  onChange={(e) => setSearch(e.target.checked)}
                />
                Search IMDb for titles that are not in the catalog
              </label>
            </>
          ) : (
            <>
              {progress && (
                <p
                  role="status"
                  className="flex items-center gap-2 text-sm text-slate-500"
                >
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Matching {progress.done} of {progress.total}…
                  {search && (
                    <button onClick={stop} className="text-rose-600 underline">
                      Stop searching IMDb
                    </button>
                  )}
                </p>
              )}
              {note && <p className="text-sm text-amber-600">{note}</p>}
              <ul className="divide-y divide-border rounded-xl border border-border">
                {rows.map((row, i) => {
                  const state = rowState(row);
                  const fresh =
                    !!row.typedId.trim() || row.choice === "new";
                  return (
                    <li key={row.line} className="space-y-2 p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="break-all text-sm font-medium text-foreground">
                          {row.line}
                        </span>
                        <Badge tone={state.tone}>{state.text}</Badge>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <select
                          aria-label={`Match for ${row.line}`}
                          value={row.choice}
                          onChange={(e) =>
                            change(i, { choice: e.target.value, typedId: "" })
                          }
                          className="input !w-auto min-w-0 flex-1"
                        >
                          {row.choice === "" && (
                            <option value="">Choose a title…</option>
                          )}
                          {choices(row).map((c) => (
                            <option key={c.value} value={c.value}>
                              {c.label}
                            </option>
                          ))}
                        </select>
                        {row.choice !== "skip" && !row.item_id && (
                          <input
                            aria-label={`IMDb id for ${row.line}`}
                            value={row.typedId}
                            onChange={(e) =>
                              change(i, { typedId: e.target.value })
                            }
                            placeholder="or IMDb id (tt…)"
                            className="input !w-40"
                          />
                        )}
                        {fresh && (
                          <select
                            aria-label={`Type of ${row.line}`}
                            value={row.media_type}
                            onChange={(e) =>
                              change(i, { media_type: e.target.value })
                            }
                            className="input !w-28"
                          >
                            <option value="movie">Movie</option>
                            <option value="series">Series</option>
                          </select>
                        )}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </>
          )}
          {error && <p className="text-sm text-rose-600">{error}</p>}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-5 py-3">
          {unchosen > 0 && !progress && (
            <span className="mr-auto text-xs text-amber-600">
              {unchosen} line(s) need a choice.
            </span>
          )}
          {rows && !progress && (
            <button
              onClick={() => setRows(null)}
              className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
            >
              Back
            </button>
          )}
          <button
            onClick={close}
            className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
          >
            Cancel
          </button>
          {!rows ? (
            <button
              onClick={match}
              disabled={!list || !pastedLines(text).length}
              className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
            >
              Match
            </button>
          ) : (
            <button
              onClick={save}
              disabled={busy || !!progress || !toAdd.length || unchosen > 0}
              className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
            >
              Add {toAdd.length} to the list
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
