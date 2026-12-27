import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Eye, Loader2, Undo2 } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { renameApi } from "@/api/endpoints";
import { Badge } from "@/components/Badge";

const primary =
  "inline-flex items-center gap-2 rounded-lg bg-teal-600 hover:bg-teal-700 text-white px-4 py-2 text-sm font-medium disabled:opacity-50";
const button =
  "inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm font-medium text-slate-600 dark:text-slate-300 hover:border-teal-400 disabled:opacity-50";
const muted = "text-xs text-slate-500 dark:text-slate-400";

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export function RenameFolders() {
  const { db, refresh } = useStore();
  const { readOnly } = useReadOnly();
  const drives = db.hardDrives.filter((h) => h.volume_serial);
  const [chosen, setChosen] = useState("");
  const driveId =
    chosen || drives.find((h) => h.is_connected)?.id || drives[0]?.id || "";
  const [update, setUpdate] = useState(false);
  const [plan, setPlan] = useState(null);
  const [ticked, setTicked] = useState(new Set());
  const [failed, setFailed] = useState([]); // rows of the last apply
  const [batches, setBatches] = useState([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const loadHistory = useCallback(async () => {
    try {
      setBatches((await renameApi.history()).batches);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    if (!readOnly) loadHistory();
  }, [loadHistory, readOnly]);

  if (readOnly) return <p className={muted}>Renaming needs the backend.</p>;
  if (!drives.length)
    return <p className={muted}>Connect a drive on the Drives tab first.</p>;

  // Never keeps ticks: what is ticked must be what is on screen.
  const clear = () => {
    setPlan(null);
    setTicked(new Set());
  };

  const load = async () => {
    clear();
    setPlan(await renameApi.preview(driveId, update));
  };

  const run = async (task) => {
    setBusy(true);
    setError("");
    setMessage("");
    setFailed([]);
    try {
      await task();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rows = plan?.rows || [];
  const ready = rows.filter((r) => r.status === "ready");

  const toggle = (id) =>
    setTicked((old) => {
      const next = new Set(old);
      if (!next.delete(id)) next.add(id);
      return next;
    });

  const apply = () => {
    const wanted = ready.filter((r) => ticked.has(r.folder));
    if (
      !confirm(
        `Apply the changes shown for ${plural(wanted.length, "folder")}? Stop seeding these in any torrent client first.`,
      )
    )
      return;
    run(async () => {
      const result = await renameApi.apply(
        driveId,
        wanted.map((r) => ({ folder: r.folder, token: r.token })),
        update,
      );
      const byId = new Map(wanted.map((r) => [r.folder, r.old_name]));
      const bad = result.results.filter((r) => !r.ok);
      setFailed(bad.map((r) => ({ ...r, name: byId.get(r.folder) })));
      setMessage(
        `${plural(result.results.length - bad.length, "folder")} changed, ${bad.length} failed.`,
      );
      await load();
      await loadHistory();
      refresh();
    });
  };

  const undo = (batch) => {
    if (!confirm("Put these folders and files back as they were?")) return;
    run(async () => {
      const result = await renameApi.undo(batch);
      setMessage(`${plural(result.undone, "change")} undone.`);
      if (result.errors.length) setError(result.errors.join(" "));
      clear();
      await loadHistory();
      refresh();
    });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <select
          aria-label="Drive"
          value={driveId}
          onChange={(e) => {
            setChosen(e.target.value);
            clear();
          }}
          disabled={busy}
          className="input w-auto"
        >
          {drives.map((h) => (
            <option key={h.id} value={h.id}>
              {h.label}
              {h.is_connected ? "" : " (not connected)"}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          <input
            type="checkbox"
            checked={update}
            disabled={busy}
            onChange={(e) => {
              setUpdate(e.target.checked);
              clear();
            }}
          />
          Also update rating and genres in standard names
        </label>
        <button onClick={() => run(load)} disabled={busy} className={primary}>
          {busy ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Eye className="h-4 w-4" />
          )}
          Preview
        </button>
      </div>

      {error && (
        <p role="alert" className="text-sm text-rose-600 dark:text-rose-400">
          {error}
        </p>
      )}
      {message && <p className="text-sm text-foreground">{message}</p>}
      {failed.map((f) => (
        <p key={f.folder} className="text-sm text-rose-600 dark:text-rose-400">
          {f.name}: {f.error}
        </p>
      ))}

      {plan && (
        <>
          <p className={muted}>
            {plural(ready.length, "folder")} can be changed,{" "}
            {rows.length - ready.length} blocked. {plan.standard} already
            standard. Only linked folders are listed.
          </p>
          {ready.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <button
                className={button}
                disabled={busy}
                onClick={() =>
                  setTicked(
                    ticked.size === ready.length
                      ? new Set()
                      : new Set(ready.map((r) => r.folder)),
                  )
                }
              >
                {ticked.size === ready.length ? "Untick all" : "Tick all"}
              </button>
              <button
                className={primary}
                disabled={busy || !ticked.size}
                onClick={apply}
              >
                Apply to {plural(ticked.size, "folder")}
              </button>
            </div>
          )}
          {rows.map((row) => (
            <Row
              key={row.folder}
              row={row}
              ticked={ticked.has(row.folder)}
              disabled={busy}
              onToggle={() => toggle(row.folder)}
            />
          ))}
        </>
      )}

      {batches.length > 0 && (
        <section className="space-y-2">
          <h3 className="font-medium text-foreground">History</h3>
          {batches.map((b) => (
            <Batch key={b.batch} batch={b} busy={busy} onUndo={undo} />
          ))}
        </section>
      )}
    </div>
  );
}

function Row({ row, ticked, disabled, onToggle }) {
  const ready = row.status === "ready";
  return (
    <div className="flex gap-3 rounded-xl border border-border bg-card p-4">
      <input
        type="checkbox"
        aria-label={`Change ${row.old_name}`}
        checked={ticked}
        disabled={disabled || !ready}
        onChange={onToggle}
        className="mt-1"
      />
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to={`/media/${row.title_id}`}
            className="font-medium text-foreground hover:text-teal-600"
          >
            {row.title}
          </Link>
          {row.merge && <Badge tone="teal">Merge</Badge>}
          {!ready && <Badge tone="rose">Blocked</Badge>}
        </div>
        {(row.sources || [row.path]).map((path) => (
          <p
            key={path}
            className="break-all font-mono text-xs text-slate-500"
          >
            {path}
          </p>
        ))}
        {ready && (
          <p className="break-all font-mono text-sm text-foreground">
            → {row.new_name}
            {row.wrap && `/${row.wrap}`}
          </p>
        )}
        {ready && row.wrap && (
          <p className={muted}>
            This folder is one season: it moves into a new series folder as{" "}
            {row.wrap}.
          </p>
        )}
        {ready &&
          row.seasons.map((s) => (
            <p key={s.from} className={muted}>
              Season folder: {s.from} → {s.to}
            </p>
          ))}
        {ready &&
          [...new Set(row.moves.map((m) => m.to))].sort().map((season) => {
            const files = row.moves.filter((m) => m.to === season);
            return (
              <details key={season} className={muted}>
                <summary className="cursor-pointer">
                  Move {plural(files.length, "file")} into {season}
                  {row.create.includes(season) && " (new folder)"}
                </summary>
                {files.map((m) => (
                  <p key={m.file} className="break-all pl-4 font-mono">
                    {m.file}
                  </p>
                ))}
              </details>
            );
          })}
        {ready && row.merge && (
          <>
            <details className={muted}>
              <summary className="cursor-pointer">
                Move {plural(row.files.length, "file")}
              </summary>
              {row.files.map((f) => (
                <p key={f.from} className="break-all pl-4 font-mono">
                  {f.from} → {f.to}
                </p>
              ))}
            </details>
            {row.removed.length > 0 && (
              <details className={muted}>
                <summary className="cursor-pointer">
                  Remove {plural(row.removed.length, "folder")} once empty
                </summary>
                {row.removed.map((path) => (
                  <p key={path} className="break-all pl-4 font-mono">
                    {path}
                  </p>
                ))}
              </details>
            )}
          </>
        )}
        {ready && row.dropped.length > 0 && (
          <p className="text-xs text-amber-700 dark:text-amber-400">
            Left out to keep the path short enough: {row.dropped.join(", ")}
          </p>
        )}
        {row.warnings.map((w) => (
          <p key={w} className="text-xs text-amber-700 dark:text-amber-400">
            {w}
          </p>
        ))}
        {!ready && (
          <p className="text-sm text-rose-600 dark:text-rose-400">
            {row.reason}
          </p>
        )}
      </div>
    </div>
  );
}

function Batch({ batch, busy, onUndo }) {
  const [open, setOpen] = useState(false);
  const count = (status) =>
    batch.operations.filter((o) => o.status === status).length;
  const done = count("done");
  return (
    <div className="rounded-xl border border-border bg-card p-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <button
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="mr-auto text-left text-foreground hover:text-teal-600"
        >
          {new Date(batch.created).toLocaleString()} · {batch.drive_label} ·{" "}
          {done} done
          {count("undone") > 0 && `, ${count("undone")} undone`}
          {count("failed") > 0 && `, ${count("failed")} failed`}
        </button>
        {done > 0 && (
          <button
            onClick={() => onUndo(batch.batch)}
            disabled={busy}
            className={button}
          >
            <Undo2 className="h-4 w-4" /> Undo
          </button>
        )}
      </div>
      {open &&
        batch.operations.map((o, i) => (
          <p
            key={i}
            className="mt-1 break-all font-mono text-xs text-slate-500"
          >
            [{o.status}]{" "}
            {o.kind === "mkdir"
              ? "new folder "
              : o.kind === "rmdir"
                ? "removed empty folder "
                : ""}
            {o.source}
            {o.target && ` → ${o.target}`}
            {o.error && ` (${o.error})`}
          </p>
        ))}
    </div>
  );
}
