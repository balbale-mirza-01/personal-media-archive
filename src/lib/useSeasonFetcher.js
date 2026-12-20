import { useRef, useState } from "react";
import { useStore } from "@/lib/StoreContext";

const isBlocked = (err) => err?.payload?.code === "imdb_blocked";

// Drives the IMDb season/episode requests of one series page: one season,
// every season in turn, or the season list. Only one run at a time. The loop
// is sequential (the backend paces IMDb requests), can be cancelled between
// seasons, and stops at the first block.
export function useSeasonFetcher(media) {
  const { refreshSeasons, fetchSeasonEpisodes } = useStore();
  const [busy, setBusy] = useState(null); // {kind: "season"|"refresh"|"all", seasonId?}
  const [progress, setProgress] = useState(null); // {index, total, seasonNumber}
  const [report, setReport] = useState(null); // [{tone: "ok"|"err"|"warn", text}]
  const [blocked, setBlocked] = useState(false);
  const cancelRef = useRef(false);

  const describe = (err) =>
    isBlocked(err)
      ? "IMDb blocked the request. Add a fresh token in the IMDb connection panel, then try again."
      : err?.message || "Request failed.";

  const fetchLine = (season, r) => {
    const lines = [
      {
        tone: "ok",
        text: `Season ${season.season_number}: ${r.created} new, ${r.updated} updated.`,
      },
    ];
    r.warnings.forEach((w) =>
      lines.push({
        tone: "warn",
        text: `Season ${season.season_number}: ${w}`,
      }),
    );
    return lines;
  };

  const fetchSeason = async (season) => {
    if (busy) return;
    setBusy({ kind: "season", seasonId: season.id });
    setReport(null);
    setBlocked(false);
    try {
      const r = await fetchSeasonEpisodes(media.id, season.id);
      setReport(fetchLine(season, r));
    } catch (err) {
      setBlocked(isBlocked(err));
      setReport([
        {
          tone: "err",
          text: `Season ${season.season_number}: ${describe(err)}`,
        },
      ]);
    } finally {
      setBusy(null);
    }
  };

  const fetchAll = async (refetchLoaded) => {
    if (busy) return;
    const todo = [...(media.seasons || [])]
      .sort((a, b) => a.season_number - b.season_number)
      .filter((s) => refetchLoaded || !s.episodes_synced_at);
    if (!todo.length) {
      setReport([{ tone: "ok", text: "Every season is already loaded." }]);
      return;
    }
    cancelRef.current = false;
    setBusy({ kind: "all" });
    setReport(null);
    setBlocked(false);
    const lines = [];
    let loaded = 0;
    let failed = 0;
    let stopped = "";
    for (let i = 0; i < todo.length; i++) {
      if (cancelRef.current) {
        stopped = "Cancelled.";
        break;
      }
      const season = todo[i];
      setProgress({
        index: i + 1,
        total: todo.length,
        seasonNumber: season.season_number,
      });
      try {
        const r = await fetchSeasonEpisodes(media.id, season.id);
        loaded += 1;
        // Only warnings are listed; a clean season needs no line.
        fetchLine(season, r)
          .filter((l) => l.tone === "warn")
          .forEach((l) => lines.push(l));
      } catch (err) {
        failed += 1;
        lines.push({
          tone: "err",
          text: `Season ${season.season_number}: ${describe(err)}`,
        });
        if (isBlocked(err)) {
          setBlocked(true);
          stopped = "Stopped: IMDb blocked the request.";
          break;
        }
      }
    }
    setProgress(null);
    setBusy(null);
    setReport([
      {
        tone: failed ? "err" : "ok",
        text:
          `${loaded} of ${todo.length} season(s) loaded` +
          (failed ? `, ${failed} failed` : "") +
          (stopped ? `. ${stopped}` : "."),
      },
      ...lines,
    ]);
  };

  const refresh = async () => {
    if (busy) return;
    setBusy({ kind: "refresh" });
    setReport(null);
    setBlocked(false);
    try {
      const r = await refreshSeasons(media.id);
      setReport([
        {
          tone: "ok",
          text: r.created.length
            ? `Added season(s) ${r.created.join(", ")}.`
            : "No new seasons on IMDb.",
        },
        ...r.warnings.map((w) => ({ tone: "warn", text: w })),
      ]);
    } catch (err) {
      setBlocked(isBlocked(err));
      setReport([{ tone: "err", text: describe(err) }]);
    } finally {
      setBusy(null);
    }
  };

  return {
    busy,
    progress,
    report,
    blocked,
    dismissReport: () => setReport(null),
    cancel: () => {
      cancelRef.current = true;
    },
    fetchSeason,
    fetchAll,
    refresh,
  };
}
