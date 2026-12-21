import React from "react";
import { SeriesToolbar } from "@/components/SeriesToolbar";
import { SeriesTree } from "@/components/SeriesTree";
import { useSeasonFetcher } from "@/lib/useSeasonFetcher";

// Toolbar and season list of one series, sharing one fetcher so a running
// "Fetch all seasons" also disables the per-season buttons.
export function SeriesSection({ media }) {
  const fetcher = useSeasonFetcher(media);
  return (
    <div className="space-y-4">
      <SeriesToolbar media={media} fetcher={fetcher} />
      <SeriesTree media={media} fetcher={fetcher} />
    </div>
  );
}
