import React, { useState } from "react";
import { Loader2, RefreshCw, DownloadCloud, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useStore } from "@/lib/StoreContext";
import { ImdbCredentialsPanel } from "@/components/ImdbCredentialsPanel";

// "12 of 73 episodes loaded (+1 un-aired)". IMDb's total counts episode 0,
// which has no file and is not counted here, so it is taken off the total
// once a loaded season shows it. "Episode N" entries made for files in a
// season that was never fetched are not counted as loaded.
export function episodeSummary(media) {
  const episodes = (media.seasons || []).flatMap((s) =>
    (s.episodes || []).filter(
      (e) =>
        s.episodes_synced_at ||
        e.imdb_id ||
        e.title !== `Episode ${e.episode_number}`,
    ),
  );
  const unaired = episodes.filter((e) => e.episode_number === 0).length;
  const loaded = episodes.length - unaired;
  const total =
    media.episodes_total != null
      ? Math.max(media.episodes_total - unaired, loaded)
      : null;
  let text =
    total != null
      ? `${loaded} of ${total} episodes loaded`
      : `${loaded} episodes loaded`;
  if (unaired) text += ` (+${unaired} un-aired)`;
  return text;
}

const TONE = {
  ok: "text-emerald-700 dark:text-emerald-400",
  warn: "text-amber-700 dark:text-amber-400",
  err: "text-rose-700 dark:text-rose-400",
};

export function SeriesToolbar({ media, fetcher }) {
  const { mode } = useStore();
  const [refetch, setRefetch] = useState(false);
  const { busy, progress, report, blocked } = fetcher;
  const offline = mode !== "api";
  const seasons = media.seasons || [];

  return (
    <div className="space-y-3 rounded-xl border border-border bg-card p-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <div className="text-sm font-medium text-foreground">
            {episodeSummary(media)}
          </div>
          <div className="text-xs text-slate-500 dark:text-slate-400">
            {seasons.length
              ? `${seasons.length} season(s). IMDb is asked about 1.5 seconds apart, one request per season.`
              : "No seasons yet. Use Refresh seasons."}
          </div>
        </div>

        <button
          onClick={fetcher.refresh}
          disabled={!!busy || offline}
          title={offline ? "Needs the backend" : undefined}
          className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-slate-600 hover:border-teal-400 disabled:opacity-50 dark:text-slate-300"
        >
          {busy?.kind === "refresh" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <RefreshCw className="h-4 w-4" />
          )}
          Refresh seasons
        </button>

        <button
          onClick={() => fetcher.fetchAll(refetch)}
          disabled={!!busy || offline || !seasons.length}
          title={offline ? "Needs the backend" : undefined}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-3 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-50"
        >
          {busy?.kind === "all" ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <DownloadCloud className="h-4 w-4" />
          )}
          Fetch all seasons
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500 dark:text-slate-400">
        <label className="inline-flex items-center gap-2">
          <input
            type="checkbox"
            checked={refetch}
            onChange={(e) => setRefetch(e.target.checked)}
            disabled={!!busy}
          />
          Re-fetch seasons that are already loaded
        </label>
        {busy?.kind === "all" && progress && (
          <>
            <span className="font-medium text-foreground">
              Season {progress.seasonNumber} ({progress.index} of{" "}
              {progress.total})
            </span>
            <button
              onClick={fetcher.cancel}
              className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 hover:border-rose-400"
            >
              <X className="h-3 w-3" /> Cancel
            </button>
            <span>Cancel takes effect after the current season.</span>
          </>
        )}
      </div>

      {report && (
        <div className="flex items-start gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs dark:bg-slate-800/40">
          <ul className="flex-1 space-y-1">
            {report.map((line, i) => (
              <li key={i} className={cn(TONE[line.tone])}>
                {line.text}
              </li>
            ))}
          </ul>
          <button
            onClick={fetcher.dismissReport}
            aria-label="Dismiss"
            className="text-slate-400 hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {blocked && (
        <div className="space-y-3 rounded-lg border border-amber-200 bg-amber-50 p-4 dark:border-amber-500/30 dark:bg-amber-500/10">
          <p className="text-sm font-medium text-amber-800 dark:text-amber-300">
            IMDb blocked the request. Add a fresh token, then try again.
          </p>
          <ImdbCredentialsPanel />
        </div>
      )}
    </div>
  );
}
