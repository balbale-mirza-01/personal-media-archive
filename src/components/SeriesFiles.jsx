import React, { useState } from "react";
import { FileVideo } from "lucide-react";
import { Badge, HardDriveBadge } from "@/components/Badge";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { mapEpisodeFiles } from "@/lib/episodeFiles";

// Files without an episode, and (on demand) a way to correct the others.
export function SeriesFiles({ media }) {
  const [showAssigned, setShowAssigned] = useState(false);
  const { assigned, unassigned } = mapEpisodeFiles(media);
  if (!assigned.length && !unassigned.length) return null;
  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 px-4 py-3">
        <FileVideo className="h-4 w-4 text-teal-500" />
        <h3 className="font-medium text-foreground">
          {unassigned.length
            ? `${unassigned.length} file(s) without an episode`
            : "Every file has its episode"}
        </h3>
        {assigned.length > 0 && (
          <button
            onClick={() => setShowAssigned((v) => !v)}
            className="ml-auto text-xs font-medium text-teal-600 hover:underline dark:text-teal-400"
          >
            {showAssigned
              ? "Hide assigned files"
              : `Change assigned files (${assigned.length})`}
          </button>
        )}
      </div>
      {[...unassigned, ...(showAssigned ? assigned : [])].map((file) => (
        // Remounted when its episode changes, so the fields follow.
        <FileRow
          key={`${file.id}:${file.episode_id}:${file.episode_number}`}
          media={media}
          file={file}
        />
      ))}
    </div>
  );
}

function FileRow({ media, file }) {
  const { db, mode, assignEpisodeFile } = useStore();
  const { readOnly } = useReadOnly();
  const seasons = [...(media.seasons || [])].sort(
    (a, b) => a.season_number - b.season_number,
  );
  const current =
    seasons.find((s) =>
      (s.episodes || []).some((e) => e.id === file.episode_id),
    ) || seasons.find((s) => s.season_number === file.season_number);
  const [seasonId, setSeasonId] = useState(current?.id || "");
  const [first, setFirst] = useState(file.episode_number ?? "");
  const [last, setLast] = useState(file.last_episode_number ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const drive = db.hardDrives.find((h) => h.id === file.hard_drive_id);
  const off = busy || readOnly || mode !== "api";
  // Never guess between seasons: an unlisted one must be chosen by the user.
  const season = seasonId || (seasons.length === 1 ? seasons[0].id : "");

  const send = async (payload) => {
    setBusy(true);
    setError("");
    try {
      await assignEpisodeFile(media.id, { file: Number(file.id), ...payload });
    } catch (err) {
      setError(err?.message || "Request failed.");
    } finally {
      setBusy(false);
    }
  };

  const submit = (event) => {
    event.preventDefault();
    send({
      season: Number(season),
      episode: Number(first),
      last_episode: last === "" ? null : Number(last),
    });
  };

  return (
    <form onSubmit={submit} className="border-t border-border px-4 py-3">
      <p className="break-all font-mono text-sm text-foreground">
        {file.file_path || file.file_name}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
        {drive && <HardDriveBadge label={drive.label} id={drive.id} />}
        {file.missing_since && <Badge tone="rose">Missing</Badge>}
        <select
          aria-label="Season"
          value={season}
          onChange={(e) => setSeasonId(e.target.value)}
          disabled={off || !seasons.length}
          className="input w-auto"
        >
          {seasons.length !== 1 && (
            <option value="">
              {seasons.length ? "Season…" : "No seasons yet"}
            </option>
          )}
          {seasons.map((s) => (
            <option key={s.id} value={s.id}>
              {s.title || `Season ${s.season_number}`}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1">
          Episode
          <input
            type="number"
            min="0"
            required
            value={first}
            onChange={(e) => setFirst(e.target.value)}
            disabled={off}
            className="input w-20"
          />
        </label>
        <label className="flex items-center gap-1">
          to
          <input
            type="number"
            min="0"
            value={last}
            onChange={(e) => setLast(e.target.value)}
            disabled={off}
            placeholder="same"
            className="input w-20"
          />
        </label>
        <button
          type="submit"
          disabled={off || !season}
          className="rounded-md border border-border px-2.5 py-1 font-medium text-slate-600 hover:border-teal-400 disabled:opacity-50 dark:text-slate-300"
        >
          Assign
        </button>
        {(file.episode_id || file.episode_number != null) && (
          <button
            type="button"
            onClick={() => send({ clear: true })}
            disabled={off}
            className="rounded-md px-2 py-1 font-medium text-rose-600 hover:underline disabled:opacity-50 dark:text-rose-400"
          >
            Not an episode
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-rose-600">
          {error}
        </p>
      )}
    </form>
  );
}
