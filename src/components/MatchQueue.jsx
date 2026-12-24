import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Loader2, Play, Square } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { queueApi } from "@/api/endpoints";
import { Badge } from "@/components/Badge";
import { cn } from "@/lib/utils";

const FILTERS = [
  { id: "pending", label: "Waiting", match: (f) => f.pending },
  { id: "review", label: "Needs review", match: (f) => f.state === "review" },
  {
    id: "not_found",
    label: "Not found",
    match: (f) => f.state === "not_found",
  },
  { id: "matched", label: "Matched", match: (f) => f.state === "matched" },
  { id: "linked", label: "Linked", match: (f) => f.state === "linked" },
  { id: "ignored", label: "Ignored", match: (f) => f.state === "ignored" },
  { id: "all", label: "All", match: () => true },
];

const STATE = {
  new: { label: "Waiting", tone: "blue" },
  review: { label: "Needs review", tone: "amber" },
  not_found: { label: "Not found", tone: "rose" },
  matched: { label: "Matched", tone: "violet" },
  linked: { label: "Linked", tone: "green" },
  ignored: { label: "Ignored", tone: "slate" },
};

const button =
  "rounded-lg border border-border px-2.5 py-1 text-xs font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50";
const primary =
  "inline-flex items-center gap-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium disabled:opacity-50";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const imdbUrl = (id) => `https://www.imdb.com/title/${id}/`;

function ImdbLink({ id }) {
  return (
    <a
      href={imdbUrl(id)}
      target="_blank"
      rel="noreferrer"
      className="font-mono text-teal-600 dark:text-teal-400 hover:underline"
    >
      {id}
    </a>
  );
}

export function MatchQueue() {
  const { db, refresh } = useStore();
  const { readOnly } = useReadOnly();
  const [folders, setFolders] = useState(null);
  const [driveId, setDriveId] = useState("");
  const [filter, setFilter] = useState("pending");
  const [progress, setProgress] = useState(null); // {done, total} while running
  const [stopping, setStopping] = useState(false);
  const [busy, setBusy] = useState(null); // id of the folder being changed
  const [error, setError] = useState("");
  const stop = useRef(false);

  const load = useCallback(async () => {
    try {
      setFolders((await queueApi.list()).folders);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    if (!readOnly) load();
  }, [load, readOnly]);

  // Leaving the tab stops the run; what was matched is already saved.
  useEffect(() => () => void (stop.current = true), []);

  if (readOnly)
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        Matching needs the backend.
      </p>
    );

  const mine = (folders || []).filter(
    (f) => !driveId || f.drive === String(driveId),
  );
  const waiting = mine.filter((f) => f.pending).length;
  const active = FILTERS.find((f) => f.id === filter);
  const shown = mine.filter(active.match);
  const running = !!progress;

  const replace = (rows) =>
    setFolders((all) =>
      all.map((old) => rows.find((row) => row.id === old.id) || old),
    );

  const run = async () => {
    stop.current = false;
    setStopping(false);
    setError("");
    const total = waiting;
    let done = 0;
    let after = 0;
    let linked = false;
    setProgress({ done, total });
    try {
      while (!stop.current) {
        const result = await queueApi.step(after, driveId);
        replace(result.folders);
        linked ||= result.folders.some((f) => f.state === "linked");
        done += result.done.length;
        after = result.cursor;
        setProgress({ done, total: Math.max(total, done + result.remaining) });
        if (result.halted) {
          setError(result.halted);
          break;
        }
        if (!result.remaining) break;
      }
    } catch (err) {
      setError(`Matching stopped: ${err.message}`);
    }
    setProgress(null);
    await load();
    if (linked) refresh();
  };

  const change = async (folder, task) => {
    setBusy(folder.id);
    setError("");
    try {
      const row = await task();
      replace([row]);
      if (row.state === "linked") refresh();
      return true;
    } catch (err) {
      setError(`${folder.name}: ${err.message}`);
      return false;
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Drive"
          value={driveId}
          onChange={(e) => setDriveId(e.target.value)}
          disabled={running}
          className="input w-auto"
        >
          <option value="">All drives</option>
          {db.hardDrives.map((h) => (
            <option key={h.id} value={h.id}>
              {h.label}
            </option>
          ))}
        </select>
        {running ? (
          <button
            onClick={() => {
              stop.current = true;
              setStopping(true);
            }}
            disabled={stopping}
            className={primary}
          >
            <Square className="h-4 w-4" />
            {stopping ? "Stopping…" : "Stop"}
          </button>
        ) : (
          <button onClick={run} disabled={!waiting} className={primary}>
            <Play className="h-4 w-4" /> Match {plural(waiting, "folder")}
          </button>
        )}
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Matching needs no token and changes nothing on the drive.
        </p>
      </div>

      {progress && (
        <div role="status" className="space-y-1">
          <p className="flex items-center gap-2 text-sm text-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            {progress.done} of {progress.total} done. Each one is saved, so you
            can stop at any time.
          </p>
          <progress
            className="h-1.5 w-full accent-teal-600"
            value={progress.done}
            max={progress.total || 1}
          />
        </div>
      )}
      {error && (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      )}

      <div className="flex flex-wrap gap-1.5">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            onClick={() => setFilter(f.id)}
            className={cn(
              "rounded-full border px-3 py-1 text-xs font-medium",
              filter === f.id
                ? "border-teal-500 text-teal-600 dark:text-teal-400"
                : "border-border text-slate-500",
            )}
          >
            {f.label} ({mine.filter(f.match).length})
          </button>
        ))}
      </div>

      {folders && !mine.length && (
        <p className="py-6 text-center text-sm text-slate-400">
          No folders yet. Add some on the Scan tab.
        </p>
      )}
      {!!mine.length && !shown.length && (
        <p className="py-6 text-center text-sm text-slate-400">
          Nothing under this filter.
        </p>
      )}

      {!!shown.length && (
        <ul className="divide-y divide-border rounded-xl border border-border bg-card">
          {shown.map((folder) => (
            <QueueRow
              key={folder.id}
              folder={folder}
              disabled={running || busy !== null}
              change={change}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function QueueRow({ folder, disabled, change }) {
  const [typed, setTyped] = useState("");
  const state = STATE[folder.state];
  const open = !folder.linked_id && folder.state !== "ignored";
  const choose = (imdbId) =>
    change(folder, () => queueApi.match(folder.id, imdbId));

  const submit = async (e) => {
    e.preventDefault();
    if (await choose(typed)) setTyped("");
  };

  return (
    <li className="space-y-2 px-3 py-3">
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="break-all text-sm font-medium text-foreground">
            {folder.name}
          </p>
          <p className="break-all text-xs text-slate-400">
            {folder.drive_label} ·{" "}
            {folder.kind === "series" ? "Series" : "Movie"} ·{" "}
            {plural(folder.file_count, "file")}
            {folder.sample_file && folder.sample_file !== folder.name && (
              <span className="font-mono"> · {folder.sample_file}</span>
            )}
          </p>
          {!folder.present && (
            <p className="text-xs text-amber-600 dark:text-amber-400">
              Not on the drive at the last scan.
            </p>
          )}
          {folder.last_error && (
            <p className="text-xs text-rose-600 dark:text-rose-400">
              {folder.last_error}
            </p>
          )}
          {folder.linked_id ? (
            <p className="text-xs text-slate-500">
              Linked to{" "}
              <Link
                to={`/media/${folder.linked_id}`}
                className="text-teal-600 dark:text-teal-400 hover:underline"
              >
                {folder.linked_title}
              </Link>
            </p>
          ) : (
            folder.imdb_id && (
              <p className="text-xs text-slate-500">
                IMDb id <ImdbLink id={folder.imdb_id} />
              </p>
            )
          )}
        </div>
        <Badge tone={state.tone}>{state.label}</Badge>
      </div>

      {open && folder.candidates.length > 0 && (
        <ul className="space-y-1.5">
          {folder.candidates.map((c) => (
            <li key={c.imdb_id} className="flex items-center gap-2 text-xs">
              {c.poster_url ? (
                <img
                  src={c.poster_url.replace("._V1_.", "._V1_UY90_.")}
                  alt=""
                  loading="lazy"
                  className="h-12 w-8 shrink-0 rounded object-cover"
                />
              ) : (
                <span className="h-12 w-8 shrink-0 rounded bg-slate-100 dark:bg-slate-700" />
              )}
              <span className="min-w-0 flex-1">
                <span className="block text-foreground">
                  {c.title}
                  {c.year ? ` (${c.year})` : ""}
                </span>
                <ImdbLink id={c.imdb_id} />
              </span>
              {c.in_library && <Badge tone="green">In your library</Badge>}
              {c.imdb_id === folder.imdb_id ? (
                <Badge tone="violet">Chosen</Badge>
              ) : (
                <button
                  onClick={() => choose(c.imdb_id)}
                  disabled={disabled}
                  aria-label={`Use ${c.title} (${c.year || "no year"}) for ${folder.name}`}
                  className={button}
                >
                  Use this
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {!folder.linked_id && (
        <div className="flex flex-wrap items-center gap-2">
          {open && (
            <form onSubmit={submit} className="flex items-center gap-2">
              <input
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                placeholder="tt0133093 or IMDb address"
                aria-label={`IMDb id for ${folder.name}`}
                className="input w-64 py-1 text-xs"
              />
              <button
                type="submit"
                disabled={disabled || !typed.trim()}
                className={button}
              >
                Set id
              </button>
            </form>
          )}
          {folder.state !== "new" && (
            <button
              onClick={() => change(folder, () => queueApi.reset(folder.id))}
              disabled={disabled}
              className={button}
            >
              {folder.state === "ignored" ? "Restore" : "Search again"}
            </button>
          )}
          {open && (
            <button
              onClick={() => change(folder, () => queueApi.ignore(folder.id))}
              disabled={disabled}
              className={button}
            >
              Ignore
            </button>
          )}
        </div>
      )}
    </li>
  );
}
