import React, { useState } from "react";
import { ChevronDown, ChevronRight, Loader2, ScanSearch } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { TitleLink } from "@/components/TitleLink";
import { useReadOnly } from "@/lib/useReadOnly";
import { driveApi } from "@/api/endpoints";
import { formatFileSize } from "@/lib/store";
import { Badge } from "@/components/Badge";
import { cn } from "@/lib/utils";

const FILTERS = [
  { id: "all", label: "All", match: () => true },
  { id: "new", label: "New", match: (i) => canAdd(i) },
  {
    id: "added",
    label: "Already added",
    match: (i) => i.files.some((f) => f.status === "added"),
  },
  {
    id: "missing",
    label: "Missing",
    match: (i) => i.files.some((f) => f.status === "missing"),
  },
  { id: "problems", label: "Problems", match: (i) => i.notes.length > 0 },
];

const STATUS = {
  new: { label: "New", tone: "blue" },
  partial: { label: "Has new files", tone: "blue" },
  added: { label: "Added", tone: "green" },
  missing: { label: "Missing", tone: "rose" },
  empty: { label: "Nothing to add", tone: "slate" },
  known: { label: "In library, will be linked", tone: "violet" },
};

// Losses older than the last scan show only under "Missing".
const visibleFiles = (item, filter) =>
  filter === "missing"
    ? item.files
    : item.files.filter((f) => f.status !== "missing" || f.new_loss);

// A folder that holds nothing but old news is left out.
const inView = (item, filter) =>
  !item.files.length || visibleFiles(item, filter).length > 0;

// The report without the records that were just forgotten.
function without(result, ids) {
  const items = result.items
    .map((item) => ({
      ...item,
      files: item.files.filter((f) => !ids.has(f.id)),
    }))
    .filter((item) => item.files.length || item.status !== "missing");
  const missing = items.flatMap((i) =>
    i.files.filter((f) => f.status === "missing"),
  );
  return {
    ...result,
    items,
    newly_missing: missing.filter((f) => f.new_loss).length,
    summary: { ...result.summary, missing: missing.length },
    replacements: result.replacements.filter((r) => !ids.has(r.id)),
  };
}

const canAdd = (item) => item.status === "new" || item.status === "partial";
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function episodeCode(f) {
  if (f.episode == null) return "";
  const two = (n) => String(n).padStart(2, "0");
  const season = f.season == null ? "" : `S${two(f.season)}`;
  const last = f.last_episode ? `-E${two(f.last_episode)}` : "";
  return `${season}E${two(f.episode)}${last}`;
}

export function DriveScan() {
  const { db, refresh, forgetFiles } = useStore();
  const { readOnly } = useReadOnly();
  const drives = db.hardDrives.filter((h) => h.volume_serial);
  const [driveId, setDriveId] = useState("");
  const [result, setResult] = useState(null);
  const [ticked, setTicked] = useState(() => new Set());
  const [open, setOpen] = useState(() => new Set());
  const [filter, setFilter] = useState("all");
  const [busy, setBusy] = useState(""); // "scan" | "add" | "replace" | "forget"
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  const selected =
    driveId || (drives.find((h) => h.is_connected) || drives[0])?.id || "";

  const choose = (id) => {
    setDriveId(id);
    setResult(null);
    setTicked(new Set());
    setError("");
    setMessage("");
  };

  const run = async (kind, task) => {
    setBusy(kind);
    setError("");
    setMessage("");
    try {
      const data = await task();
      setResult(data);
      setTicked(new Set());
      refresh();
      return data;
    } catch (err) {
      setError(err.message);
      return null;
    } finally {
      setBusy("");
    }
  };

  const scan = () => run("scan", () => driveApi.scan(selected));

  const add = async () => {
    const data = await run("add", () =>
      driveApi.add(selected, [...ticked], result.since),
    );
    if (!data) return;
    const { added, matched, not_found } = data.done;
    setMessage(
      `${plural(added, "file")} added` +
        (matched ? `, ${plural(matched, "existing record")} linked` : "") +
        (not_found.length
          ? `. No longer on the drive: ${not_found.join(", ")}`
          : "."),
    );
  };

  const replace = (pair) =>
    run("replace", () =>
      driveApi.replace(selected, pair.id, pair.new, result.since),
    );

  const dismiss = (pair) =>
    setResult({
      ...result,
      replacements: result.replacements.filter((r) => r.id !== pair.id),
    });

  const forget = async (body) => {
    const ids = new Set(
      body.files ||
        result.items.flatMap((i) =>
          i.files
            .filter((f) => f.status === "missing" && !f.moving_to)
            .map((f) => f.id),
        ),
    );
    const what =
      ids.size === 1
        ? "this missing file"
        : `all ${ids.size} missing files on this drive`;
    if (
      !window.confirm(
        `Forget ${what}? The record is deleted from the database. Nothing on the disk changes.`,
      )
    )
      return;
    setBusy("forget");
    setError("");
    setMessage("");
    try {
      const count = await forgetFiles(selected, body);
      setResult(without(result, ids));
      setMessage(`${plural(count, "missing file")} forgotten.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  };

  const toggle = (set, setter, key) => {
    const next = new Set(set);
    if (!next.delete(key)) next.add(key);
    setter(next);
  };

  if (readOnly)
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        Scanning a drive needs the backend.
      </p>
    );
  if (!drives.length)
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        Add a drive on the Drives tab first.
      </p>
    );

  const match = FILTERS.find((f) => f.id === filter).match;
  const count = (f) =>
    result.items.filter((i) => inView(i, f.id) && f.match(i)).length;
  const shown = result
    ? result.items.filter((i) => inView(i, filter) && match(i))
    : [];
  const addable = shown.filter(canAdd);
  // Files waiting to turn up on another drive are not forgotten with the rest.
  const forgettable = result
    ? result.items
        .flatMap((i) => i.files)
        .filter((f) => f.status === "missing" && !f.moving_to).length
    : 0;
  const allTicked =
    addable.length > 0 && addable.every((i) => ticked.has(i.path));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Drive"
          value={selected}
          onChange={(e) => choose(e.target.value)}
          disabled={!!busy}
          className="input w-auto"
        >
          {drives.map((h) => (
            <option key={h.id} value={h.id}>
              {h.label}
              {h.is_connected ? "" : " (not connected)"}
            </option>
          ))}
        </select>
        <button
          onClick={scan}
          disabled={!!busy}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium disabled:opacity-50"
        >
          {busy === "scan" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <ScanSearch className="h-4 w-4" />
          )}
          {result ? "Scan again" : "Scan drive"}
        </button>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Scanning only reads the disk. Nothing is added until you tick it.
        </p>
      </div>

      {error && (
        <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
      )}
      {message && (
        <p role="status" className="text-sm text-emerald-600">
          {message}
        </p>
      )}

      {result && (
        <>
          <p className="text-sm text-foreground">
            {plural(result.summary.folders, "folder")},{" "}
            {plural(result.summary.files, "video file")}: {result.summary.new}{" "}
            new, {result.summary.added} already added, {result.summary.missing}{" "}
            missing
            {result.summary.missing > 0 &&
              ` (${result.newly_missing} since the last scan)`}
            .
          </p>
          {result.warnings.map((w) => (
            <p key={w} className="text-sm text-amber-600 dark:text-amber-400">
              {w}
            </p>
          ))}

          {result.moved.length > 0 && (
            <div className="rounded-xl border border-emerald-300 dark:border-emerald-800/50 bg-card p-3 text-xs">
              <p className="text-sm font-medium text-foreground">
                {plural(result.moved.length, "planned move")} confirmed
              </p>
              <ul className="mt-1 space-y-1">
                {result.moved.map((m) => (
                  <li key={m.to} className="break-all font-mono text-slate-500">
                    {m.from_drive}: {m.from} → {m.to}
                    {m.old_still_there && (
                      <span className="ml-2 font-sans text-amber-600">
                        The old copy is still on {m.from_drive}: delete it.
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.deleted.length > 0 && (
            <div className="rounded-xl border border-border bg-card p-3 text-xs">
              <p className="text-sm font-medium text-foreground">
                {plural(result.deleted.length, "deleted file")} removed from the
                catalog
              </p>
              <ul className="mt-1 space-y-1">
                {result.deleted.map((d) => (
                  <li key={d.path} className="break-all font-mono text-slate-500">
                    {d.path}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.renamed.length > 0 && (
            <div className="rounded-xl border border-border bg-card p-3 text-xs">
              <p className="text-sm font-medium text-foreground">
                {plural(result.renamed.length, "renamed file")} recognised
              </p>
              <ul className="mt-1 space-y-1">
                {result.renamed.map((r) => (
                  <li key={r.to} className="break-all font-mono text-slate-500">
                    {r.from} → {r.to}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {result.replacements.length > 0 && (
            <div className="rounded-xl border border-amber-300 dark:border-amber-800/50 bg-card p-3">
              <p className="text-sm font-medium text-foreground">
                Same episode, different file. Is it the one that went missing?
              </p>
              <ul className="mt-2 space-y-3">
                {result.replacements.map((r) => (
                  <li key={r.id} className="text-xs">
                    <p className="font-medium text-slate-600 dark:text-slate-300">
                      {r.folder} {episodeCode(r)}
                    </p>
                    <p className="break-all font-mono text-slate-500">
                      Missing: {r.old} ({formatFileSize(r.old_size)})
                    </p>
                    <p className="break-all font-mono text-slate-500">
                      New: {r.new} ({formatFileSize(r.new_size)})
                    </p>
                    <div className="mt-1 flex flex-wrap gap-2">
                      <button
                        onClick={() => replace(r)}
                        disabled={!!busy}
                        className="rounded-md bg-teal-600 hover:bg-teal-700 px-2.5 py-1 font-medium text-white disabled:opacity-50"
                      >
                        Yes, keep its record
                      </button>
                      <button
                        onClick={() => dismiss(r)}
                        disabled={!!busy}
                        className="rounded-md border border-border px-2.5 py-1 font-medium text-slate-600 dark:text-slate-300"
                      >
                        No
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5">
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
                {f.label} ({count(f)})
              </button>
            ))}
          </div>

          {filter === "missing" && forgettable > 0 && (
            <button
              onClick={() => forget({ all: true })}
              disabled={!!busy}
              className="rounded-lg border border-rose-300 dark:border-rose-800/50 px-3 py-1.5 text-sm font-medium text-rose-600 dark:text-rose-400 disabled:opacity-50"
            >
              Forget all missing ({forgettable})
            </button>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={allTicked}
                disabled={!addable.length || !!busy}
                onChange={() => {
                  const next = new Set(ticked);
                  addable.forEach((i) =>
                    allTicked ? next.delete(i.path) : next.add(i.path),
                  );
                  setTicked(next);
                }}
              />
              Tick all shown
            </label>
            <button
              onClick={add}
              disabled={!ticked.size || !!busy}
              className="ml-auto inline-flex items-center gap-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium disabled:opacity-50"
            >
              {busy === "add" && <Loader2 className="h-4 w-4 animate-spin" />}
              Add {plural(ticked.size, "folder")}
            </button>
          </div>

          {["movie", "series"].map((kind) => {
            const rows = shown.filter((i) => i.kind === kind);
            if (!rows.length) return null;
            return (
              <section key={kind}>
                <h3 className="mb-2 text-sm font-semibold text-foreground">
                  {kind === "movie" ? "Movies" : "Series"} ({rows.length})
                </h3>
                <ul className="divide-y divide-border rounded-xl border border-border bg-card">
                  {rows.map((item) => {
                    const expanded = open.has(item.path);
                    const Chevron = expanded ? ChevronDown : ChevronRight;
                    const status = STATUS[item.status];
                    return (
                      <li key={item.path} className="px-3 py-2">
                        <div className="flex items-start gap-2">
                          <input
                            type="checkbox"
                            className="mt-1"
                            aria-label={`Tick ${item.name}`}
                            checked={ticked.has(item.path)}
                            disabled={!canAdd(item) || !!busy}
                            onChange={() =>
                              toggle(ticked, setTicked, item.path)
                            }
                          />
                          <button
                            onClick={() => toggle(open, setOpen, item.path)}
                            aria-expanded={expanded}
                            className="flex min-w-0 flex-1 items-start gap-1.5 text-left"
                          >
                            <Chevron className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                            <span className="min-w-0">
                              <span className="block text-sm font-medium text-foreground">
                                {item.title}
                                {item.year ? ` (${item.year})` : ""}
                              </span>
                              <span className="block break-all font-mono text-xs text-slate-400">
                                {item.name}
                              </span>
                              {item.notes.map((note) => (
                                <span
                                  key={note}
                                  className="block text-xs text-amber-600 dark:text-amber-400"
                                >
                                  {note}
                                </span>
                              ))}
                            </span>
                          </button>
                          <span className="text-xs text-slate-400">
                            {plural(visibleFiles(item, filter).length, "file")}
                          </span>
                          <Badge tone={status.tone}>{status.label}</Badge>
                        </div>
                        {item.linked_id && (
                          // Outside the row's button: a link cannot sit in one.
                          <p className="pl-11 text-xs text-slate-500">
                            Linked to{" "}
                            <TitleLink
                              id={item.linked_id}
                              title={item.linked_title}
                            />
                          </p>
                        )}
                        {expanded && (
                          <ul className="mt-2 space-y-1 pl-10">
                            {visibleFiles(item, filter).map((f) => (
                              <li
                                key={f.path}
                                className="flex flex-wrap items-center gap-2 text-xs"
                              >
                                <span className="break-all font-mono text-slate-600 dark:text-slate-300">
                                  {f.path}
                                </span>
                                <span className="text-slate-400">
                                  {episodeCode(f)}
                                </span>
                                <span className="text-slate-400">
                                  {formatFileSize(f.size)}
                                </span>
                                {f.status !== "added" && (
                                  <Badge tone={STATUS[f.status].tone}>
                                    {STATUS[f.status].label}
                                  </Badge>
                                )}
                                {f.moving_to && (
                                  <Badge tone="amber">
                                    Waiting on {f.moving_to}
                                  </Badge>
                                )}
                                {f.status === "missing" && (
                                  <button
                                    onClick={() => forget({ files: [f.id] })}
                                    disabled={!!busy}
                                    aria-label={`Forget ${f.path}`}
                                    className="rounded-md border border-border px-2 py-0.5 font-medium text-slate-500 hover:border-rose-400 hover:text-rose-600"
                                  >
                                    Forget
                                  </button>
                                )}
                              </li>
                            ))}
                          </ul>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}

          {!shown.length && (
            <p className="py-6 text-center text-sm text-slate-400">
              Nothing under this filter.
            </p>
          )}

          {result.skipped.length > 0 && (
            <details className="text-sm text-slate-500 dark:text-slate-400">
              <summary className="cursor-pointer">
                {plural(result.skipped.length, "file")} skipped
              </summary>
              <ul className="mt-2 space-y-1 text-xs">
                {result.skipped.map((s) => (
                  <li key={s.path}>
                    <span className="break-all font-mono">{s.path}</span> —{" "}
                    {s.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}
