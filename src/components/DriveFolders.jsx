import React, { useState } from "react";
import { Link } from "react-router-dom";
import { Folder, FileVideo, Search } from "lucide-react";
import { Badge } from "@/components/Badge";
import { formatSynced } from "@/lib/formatSynced";
import { cn } from "@/lib/utils";

const FILTERS = [
  { id: "all", label: "All", match: () => true },
  { id: "movie", label: "Movies", match: (f) => f.kind === "movie" },
  { id: "series", label: "Series", match: (f) => f.kind === "series" },
  { id: "unlinked", label: "Not linked", match: (f) => !f.media_item_id },
  { id: "missing", label: "Missing", match: (f) => !f.present },
];

const UNLINKED = {
  new: "Waiting for a match",
  review: "Needs review",
  not_found: "Not found on IMDb",
  matched: "Matched, details not fetched",
  ignored: "Ignored",
};

// The title folders added from this drive's scans, as of the last scan, so the
// drive's contents can be looked up without plugging it in.
export function DriveFolders({ drive, media }) {
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const titles = new Map(media.map((m) => [m.id, m]));
  const titleOf = (f) => titles.get(f.media_item_id);
  const nameOf = (f) =>
    titleOf(f)?.title_english || titleOf(f)?.title_original || "";

  const folders = [...(drive.folders || [])].sort((a, b) =>
    a.relative_path.localeCompare(b.relative_path, undefined, {
      numeric: true,
      sensitivity: "base",
    }),
  );
  const query = search.trim().toLowerCase();
  const found = folders.filter((f) =>
    `${f.relative_path} ${nameOf(f)}`.toLowerCase().includes(query),
  );
  const shown = found.filter(FILTERS.find((f) => f.id === filter).match);

  return (
    <section className="rounded-xl border border-border bg-card overflow-hidden">
      <div className="space-y-3 border-b border-border px-5 py-4">
        <div>
          <h3 className="font-semibold text-foreground">
            Folders on this drive
          </h3>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Folders added from a scan.{" "}
            {drive.last_scan_at
              ? `Last scan: ${formatSynced(drive.last_scan_at)}.`
              : "Not scanned yet."}
          </p>
        </div>
        {folders.length > 0 && (
          <>
            <div className="relative">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                aria-label="Search folders"
                placeholder="Search folders or titles…"
                className="input"
                style={{ paddingLeft: "2.25rem" }}
              />
            </div>
            <div className="flex flex-wrap gap-1.5">
              {FILTERS.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  aria-pressed={filter === f.id}
                  onClick={() => setFilter(f.id)}
                  className={cn(
                    "rounded-full border px-3 py-1 text-xs font-medium",
                    filter === f.id
                      ? "border-teal-500 text-teal-600 dark:text-teal-400"
                      : "border-border text-slate-500",
                  )}
                >
                  {f.label} ({found.filter(f.match).length})
                </button>
              ))}
            </div>
          </>
        )}
      </div>
      {!drive.folders ? (
        <Empty>
          This offline copy has no folder list. Open the app once with the
          backend running.
        </Empty>
      ) : !folders.length ? (
        <Empty>
          No folders yet. <Link to="/library?tab=scan">Scan this drive</Link>{" "}
          and add its folders.
        </Empty>
      ) : !shown.length ? (
        <Empty>No folders match.</Empty>
      ) : (
        <ul className="divide-y divide-border">
          {shown.map((f) => (
            <FolderRow key={f.id} folder={f} name={nameOf(f)} />
          ))}
        </ul>
      )}
    </section>
  );
}

function FolderRow({ folder, name }) {
  const parts = folder.relative_path.split("/");
  // A video lying directly in Movies or Series is listed as its own entry.
  const loose = /\.(mkv|mp4|avi)$/i.test(parts[parts.length - 1]);
  const Icon = loose ? FileVideo : Folder;
  const guess = folder.parsed_title
    ? `${folder.parsed_title}${folder.parsed_year ? ` (${folder.parsed_year})` : ""}`
    : "";
  return (
    <li className="flex items-start gap-3 px-5 py-3">
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
      <div className="min-w-0 flex-1">
        {name ? (
          <Link
            to={`/media/${folder.media_item_id}`}
            className="font-medium text-foreground hover:text-teal-600"
          >
            {name}
          </Link>
        ) : (
          <p className="font-medium text-foreground">{guess || "Untitled"}</p>
        )}
        <p className="break-all font-mono text-xs text-slate-500 dark:text-slate-400">
          {folder.relative_path}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          {!folder.media_item_id && UNLINKED[folder.state] && (
            <Badge tone="amber">{UNLINKED[folder.state]}</Badge>
          )}
          {!folder.present && <Badge tone="rose">Missing at last scan</Badge>}
          <span className="text-xs text-slate-400 dark:text-slate-500">
            {folder.file_count} video{" "}
            {folder.file_count === 1 ? "file" : "files"}
          </span>
        </div>
      </div>
    </li>
  );
}

function Empty({ children }) {
  return (
    <p className="px-5 py-8 text-center text-sm text-slate-400 [&_a]:underline">
      {children}
    </p>
  );
}
