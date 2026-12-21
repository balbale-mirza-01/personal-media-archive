import React from "react";
import { WifiOff, RefreshCw } from "lucide-react";
import { useStore } from "@/lib/StoreContext";
import { formatSynced } from "@/lib/formatSynced";

// Shown under the header while the app runs on the stored offline copy.
export function OfflineBanner() {
  const { readOnly, snapshotMeta, noSnapshot, reconnect, reconnecting } =
    useStore();
  if (!readOnly) return null;
  return (
    <div
      role="status"
      data-testid="offline-banner"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-200 dark:border-amber-800/50 bg-amber-50 dark:bg-amber-950/40 px-4 lg:px-6 py-2 text-xs text-amber-800 dark:text-amber-300"
    >
      <WifiOff className="h-3.5 w-3.5 shrink-0" />
      {noSnapshot ? (
        <span>
          Backend offline and no offline copy yet. Connect to the backend once
          to create one.
        </span>
      ) : (
        <span>
          Offline copy, read-only. Last synced{" "}
          {formatSynced(snapshotMeta?.synced_at)}.
        </span>
      )}
      <button
        onClick={reconnect}
        disabled={reconnecting}
        className="ml-auto inline-flex items-center gap-1.5 rounded-md border border-amber-300 dark:border-amber-700 px-2 py-1 font-medium hover:bg-amber-100 dark:hover:bg-amber-900/40 disabled:opacity-60"
      >
        <RefreshCw className={`h-3 w-3 ${reconnecting ? "animate-spin" : ""}`} />
        {reconnecting ? "Checking…" : "Reconnect"}
      </button>
    </div>
  );
}
