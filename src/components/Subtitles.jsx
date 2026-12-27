import React, { useState } from "react";
import { Badge } from "@/components/Badge";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { cn } from "@/lib/utils";
import { LANGUAGES, hasSubtitle, titleSubtitles } from "@/lib/subtitles";

// "FA" and "EN" on a film; "FA 5/7" (episodes on disk) on a series.
export function SubtitleBadges({ media }) {
  const counts = titleSubtitles(media);
  return LANGUAGES.filter(({ code }) => counts[code].have > 0).map(
    ({ code, short, name }) => {
      const { have, total } = counts[code];
      const series = media.type === "series";
      return (
        <Badge key={code} tone="green">
          <span
            title={
              series
                ? `${name} subtitle: ${have} of ${total} episodes on disk`
                : `Has ${name} subtitle`
            }
          >
            {series ? `${short} ${have}/${total}` : short}
          </span>
        </Badge>
      );
    },
  );
}

// The user's ticks for one file, or for the files of one episode.
export function SubtitleToggles({ mediaId, files }) {
  const { mode, setSubtitle } = useStore();
  const { readOnly } = useReadOnly();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const off = busy || readOnly || mode !== "api";
  const ticked = LANGUAGES.filter(({ code }) =>
    files.some((f) => code in (f.subtitle_ticks || {})),
  );

  const send = async (languages, has) => {
    setBusy(true);
    setError("");
    try {
      for (const lang of languages) {
        await setSubtitle(
          mediaId,
          files.map((f) => f.id),
          lang,
          has,
        );
      }
    } catch (err) {
      setError(err?.message || "Request failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="inline-flex shrink-0 items-center gap-1">
      {LANGUAGES.map(({ code, short, name }) => {
        const has = hasSubtitle(files, code);
        const byHand = ticked.some((t) => t.code === code);
        return (
          <button
            key={code}
            type="button"
            aria-pressed={has}
            aria-label={`${name} subtitle`}
            title={`${has ? "Has" : "No"} ${name} subtitle (${
              byHand ? "your tick" : "found by the scan"
            }). Click to change.`}
            disabled={off}
            onClick={() => send([code], !has)}
            className={cn(
              "rounded-full border px-2 py-0.5 text-xs font-medium disabled:cursor-default",
              has
                ? "border-emerald-500 bg-emerald-100 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300"
                : "border-dashed border-slate-300 text-slate-400 dark:border-slate-600 dark:text-slate-500",
            )}
          >
            {has ? "✓ " : ""}
            {short}
          </button>
        );
      })}
      {ticked.length > 0 && !off && (
        <button
          type="button"
          onClick={() =>
            send(
              ticked.map((t) => t.code),
              null,
            )
          }
          title="Remove your tick and use what the scan found"
          className="text-xs text-slate-500 underline hover:text-teal-600 dark:text-slate-400"
        >
          auto
        </button>
      )}
      {error && (
        <span role="alert" className="text-xs text-rose-600">
          {error}
        </span>
      )}
    </span>
  );
}
