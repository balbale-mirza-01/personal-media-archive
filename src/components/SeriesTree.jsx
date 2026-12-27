import React, { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Download,
  Eye,
  Loader2,
  Star,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { Badge, HardDriveBadge } from "@/components/Badge";
import { isOnDisk, mapEpisodeFiles } from "@/lib/episodeFiles";
import { SubtitleToggles } from "@/components/Subtitles";

export function SeriesTree({ media, fetcher }) {
  const { mode } = useStore();
  const [openSeasons, setOpenSeasons] = useState(() => {
    const map = {};
    (media.seasons || []).forEach((s) => (map[s.id] = true));
    return map;
  });

  const toggle = (id) => setOpenSeasons((p) => ({ ...p, [id]: !p[id] }));
  const { byEpisode } = mapEpisodeFiles(media);
  const hasFiles = (media.files || []).length > 0;

  return (
    <div className="rounded-xl border border-border bg-card overflow-hidden">
      {(media.seasons || []).map((season) => {
        const sProg = seasonProgress(season);
        const open = openSeasons[season.id];
        const counted = (season.episodes || []).filter((e) => !isUnaired(e));
        const onDisk = counted.filter((e) =>
          isOnDisk(byEpisode.get(e.id)),
        ).length;
        return (
          <div key={season.id} className="border-b border-border last:border-0">
            <div className="flex items-center hover:bg-slate-50 dark:hover:bg-slate-800/40 transition-colors">
              <button
                onClick={() => toggle(season.id)}
                className="flex min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left"
              >
                {open ? (
                  <ChevronDown className="h-4 w-4 text-slate-400" />
                ) : (
                  <ChevronRight className="h-4 w-4 text-slate-400" />
                )}
                <span className="whitespace-nowrap font-medium text-foreground">
                  {season.title}
                </span>
                <span className="text-xs text-slate-500 dark:text-slate-400">
                  {season.year}
                </span>
                <div className="ml-auto flex items-center gap-3">
                  {hasFiles && (
                    <span className="whitespace-nowrap text-xs font-medium text-blue-600 dark:text-blue-400">
                      {season.episodes_synced_at
                        ? `${onDisk} of ${counted.length} on disk`
                        : `${onDisk} on disk`}
                    </span>
                  )}
                  {sProg.avgRating && (
                    <span className="inline-flex items-center gap-1 text-xs text-slate-500 dark:text-slate-400">
                      <Star className="h-3 w-3 fill-amber-400 text-amber-400" />{" "}
                      {sProg.avgRating}
                    </span>
                  )}
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    {sProg.watched}/{sProg.total}
                  </span>
                  <div className="h-1.5 w-16 rounded-full bg-slate-100 dark:bg-slate-700 overflow-hidden">
                    <div
                      className="h-full bg-teal-500"
                      style={{ width: `${sProg.pct}%` }}
                    />
                  </div>
                </div>
              </button>
              {fetcher && (
                <SeasonFetch
                  season={season}
                  fetcher={fetcher}
                  offline={mode !== "api"}
                />
              )}
            </div>
            {open && (
              <div className="divide-y divide-border border-t border-border">
                {(season.episodes || []).length === 0 && (
                  <p className="px-4 py-3 pl-12 text-sm text-slate-500 dark:text-slate-400">
                    {season.episodes_synced_at
                      ? "IMDb lists no episodes for this season."
                      : "Episodes not loaded yet. Use Fetch episodes."}
                  </p>
                )}
                {(season.episodes || []).map((ep) => (
                  <EpisodeRow
                    key={ep.id}
                    mediaId={media.id}
                    episode={ep}
                    files={byEpisode.get(ep.id)}
                    hasFiles={hasFiles}
                  />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

// IMDb lists an un-aired episode as number 0. No file is expected for it, so it
// cannot be marked watched and is left out of every count.
const isUnaired = (episode) => episode.episode_number === 0;

function SeasonFetch({ season, fetcher, offline }) {
  const loading =
    fetcher.busy?.kind === "season" && fetcher.busy.seasonId === season.id;
  const loaded = !!season.episodes_synced_at;
  return (
    <div className="flex shrink-0 items-center gap-2 pr-4">
      <span
        className={cn(
          "hidden rounded-full px-2 py-0.5 text-xs sm:inline",
          loaded
            ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-400"
            : "bg-slate-100 text-slate-500 dark:bg-slate-800 dark:text-slate-400",
        )}
      >
        {loaded
          ? `Updated ${new Date(season.episodes_synced_at).toLocaleDateString()}`
          : "Not loaded"}
      </span>
      <button
        onClick={() => fetcher.fetchSeason(season)}
        disabled={!!fetcher.busy || offline}
        title={offline ? "Needs the backend" : undefined}
        className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1 text-xs font-medium text-slate-600 hover:border-teal-400 disabled:opacity-50 dark:text-slate-300"
      >
        {loading ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : (
          <Download className="h-3.5 w-3.5" />
        )}
        {loaded ? "Update" : "Fetch episodes"}
      </button>
    </div>
  );
}

const compact = new Intl.NumberFormat("en", { notation: "compact" });

function EpisodeFiles({ files, hasFiles, unaired }) {
  const { db } = useStore();
  if (!files) {
    if (!hasFiles || unaired) return null;
    return (
      <span className="text-xs text-slate-400 dark:text-slate-500">
        Not on disk
      </span>
    );
  }
  // Drives holding it; a drive where it is only missing is not listed.
  const present = files.filter((f) => !f.missing_since);
  const drives = db.hardDrives.filter((h) =>
    present.some((f) => f.hard_drive_id === h.id),
  );
  if (!present.length) return <Badge tone="rose">Missing</Badge>;
  if (!drives.length) return <Badge tone="blue">On disk</Badge>;
  return drives.map((h) => (
    <HardDriveBadge key={h.id} label={h.label} id={h.id} />
  ));
}

function EpisodeRow({ mediaId, episode, files, hasFiles }) {
  const present = (files || []).filter((f) => !f.missing_since);
  const { setEpisodeStatus } = useStore();
  const { ro } = useReadOnly();
  const unaired = isUnaired(episode);
  const watched = !unaired && episode.watch_status === "watched";
  return (
    <div className="flex flex-wrap items-center gap-3 px-4 py-2.5 pl-12 hover:bg-slate-50 dark:hover:bg-slate-800/30 transition-colors">
      <button
        disabled={unaired}
        title={unaired ? "Un-aired, no file expected" : undefined}
        onClick={() =>
          setEpisodeStatus(
            mediaId,
            episode.id,
            watched ? "unwatched" : "watched",
          )
        }
        className={cn(
          "flex h-6 w-6 items-center justify-center rounded-md border transition-colors",
          unaired && "cursor-not-allowed opacity-40",
          watched
            ? "bg-teal-500 border-teal-500 text-white"
            : "border-slate-300 dark:border-slate-600 text-transparent hover:border-teal-400",
        )}
        {...ro}
      >
        <Eye className={cn("h-3.5 w-3.5", watched ? "text-white" : "hidden")} />
      </button>
      <span className="text-xs font-mono text-slate-400 dark:text-slate-500 w-8 shrink-0">
        E{String(episode.episode_number).padStart(2, "0")}
      </span>
      <span className="min-w-[10rem] flex-1 truncate text-sm text-foreground">
        {episode.title}
      </span>
      {present.length > 0 && (
        <SubtitleToggles mediaId={mediaId} files={present} />
      )}
      <EpisodeFiles files={files} hasFiles={hasFiles} unaired={unaired} />
      {unaired && (
        <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
          Un-aired, no file expected
        </span>
      )}
      {episode.air_date && (
        <span className="hidden text-xs text-slate-400 dark:text-slate-500 md:inline">
          {episode.air_date}
        </span>
      )}
      {episode.imdb_rating && (
        <span className="inline-flex items-center gap-1 text-xs text-slate-500 dark:text-slate-400">
          <Star className="h-3 w-3 fill-amber-400 text-amber-400" />{" "}
          {episode.imdb_rating}
          {episode.imdb_votes ? (
            <span className="text-slate-400 dark:text-slate-500">
              ({compact.format(episode.imdb_votes)})
            </span>
          ) : null}
        </span>
      )}
      {episode.runtime && (
        <span className="text-xs text-slate-400 dark:text-slate-500">
          {episode.runtime}m
        </span>
      )}
      <span className="text-xs text-slate-400 dark:text-slate-500 font-mono hidden sm:inline">
        {episode.imdb_id}
      </span>
    </div>
  );
}

function seasonProgress(season) {
  const eps = (season.episodes || []).filter((e) => !isUnaired(e));
  const watched = eps.filter((e) => e.watch_status === "watched").length;
  const rated = eps.filter((e) => e.imdb_rating);
  const avg = rated.length
    ? +(rated.reduce((s, e) => s + e.imdb_rating, 0) / rated.length).toFixed(1)
    : null;
  return {
    watched,
    total: eps.length,
    pct: eps.length ? Math.round((watched / eps.length) * 100) : 0,
    avgRating: avg,
  };
}
