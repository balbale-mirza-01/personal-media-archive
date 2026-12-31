// Titles held more than once, and the files waiting to be moved or deleted.
import Papa from "papaparse";
import { mapEpisodeFiles } from "./episodeFiles";

const MAX_SPAN = 10; // as in episodeFiles.js
const pad = (n) => String(n).padStart(2, "0");
const code = (season, n) =>
  season == null ? `E${pad(n)}` : `S${pad(season)}E${pad(n)}`;

const PART = /(?<![a-z0-9])(?:cd|disc|disk|part|pt)[ ._-]{0,2}(\d{1,2})(?![a-z0-9])/i;
const PART_FOLDER = /^(?:cd|disc|disk|part|pt)[ ._-]?(\d{1,2})$/i;

// The path without its drive letter: letters change, the file does not.
const plainPath = (path) =>
  (path || "")
    .replace(/\\/g, "/")
    .replace(/^[a-z]:/i, "")
    .toLowerCase();

// Two records of one path on one drive are one file.
const fileKey = (f) =>
  f.file_path
    ? `${f.hard_drive_id}|${plainPath(f.file_path)}`
    : `record ${f.id}`;

/** {part, key}: which part of a split film a file is (null: the whole). */
function partOf(f) {
  const folders = plainPath(f.file_path).split("/").slice(0, -1);
  const stem = (f.file_name || "").toLowerCase().replace(/\.[^.]+$/, "");
  const named = PART.exec(stem);
  const foldered = PART_FOLDER.exec(folders.at(-1) || "");
  let part = null;
  if (named) part = Number(named[1]);
  else if (foldered) part = Number(foldered[1]);
  else if (f.is_multi_part) part = f.part_number;
  if (part === null) return { part, key: fileKey(f) };
  if (foldered) folders.pop();
  const rest = named ? stem.replace(PART, "") : stem;
  return {
    part,
    key: `${f.hard_drive_id}|${folders.join("/")}|${foldered ? "" : rest}`,
  };
}

/** The copies among `files`: [{files, parts: Set | null}]. */
function versions(files) {
  const found = new Map();
  for (const f of files) {
    const { part, key } = partOf(f);
    const version = found.get(key) || {
      files: [],
      parts: part === null ? null : new Set(),
    };
    version.files.push(f);
    if (part !== null) version.parts?.add(part);
    found.set(key, version);
  }
  return [...found.values()];
}

// Parts 1 and 2 on two drives are one copy between them, not two.
const overlap = (a, b) =>
  !a.parts || !b.parts || [...a.parts].some((p) => b.parts.has(p));

/** True when `kept` holds everything `other` does. */
function covers(kept, other, lastPart) {
  if (!kept.parts) return true;
  if (other.parts) return [...other.parts].every((p) => kept.parts.has(p));
  // A whole file goes only for a set of parts with none left out.
  return (
    lastPart >= 2 &&
    Array.from({ length: lastPart }, (_, i) => i + 1).every((p) =>
      kept.parts.has(p),
    )
  );
}

/** file id -> what the file holds: "film", or its episodes. */
function holdings(media) {
  const labels = new Map();
  const add = (file, label) => {
    const set = labels.get(file.id) || new Set();
    labels.set(file.id, set.add(label));
  };
  if (media.type !== "series") {
    (media.files || []).forEach((f) => add(f, "film"));
    return labels;
  }
  const { byEpisode, unassigned } = mapEpisodeFiles(media);
  const byId = new Map();
  (media.seasons || []).forEach((s) =>
    (s.episodes || []).forEach((e) =>
      byId.set(e.id, code(s.season_number, e.episode_number)),
    ),
  );
  byEpisode.forEach((files, id) =>
    files.forEach((f) => add(f, byId.get(id))),
  );
  // Files whose season was never listed still say what they hold. With no
  // season number, only files of one folder can be the same episode.
  unassigned.forEach((f) => {
    const first = f.episode_number;
    if (first == null) return;
    const last = f.last_episode_number;
    const end =
      last != null && last > first && last < first + MAX_SPAN ? last : first;
    const where =
      f.season_number == null
        ? `${plainPath(f.file_path).replace(/[^/]*$/, "")}|`
        : "";
    for (let n = first; n <= end; n++)
      add(f, where + code(f.season_number, n));
  });
  return labels;
}

const shown = (label) => label.slice(label.lastIndexOf("|") + 1);

/**
 * [{key, label, versions}] for everything held more than once. A file a scan
 * marked missing is not a copy.
 */
export function extraCopies(media) {
  const labels = holdings(media);
  const byLabel = new Map();
  (media.files || [])
    .filter((f) => !f.missing_since)
    .forEach((f) =>
      (labels.get(f.id) || []).forEach((label) =>
        byLabel.set(label, [...(byLabel.get(label) || []), f]),
      ),
    );
  return [...byLabel]
    .map(([key, files]) => ({
      key,
      label: shown(key),
      versions: versions(files),
    }))
    .filter((g) =>
      g.versions.some((a, i) =>
        g.versions.slice(i + 1).some((b) => overlap(a, b)),
      ),
    )
    .sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * What "Keep this one" does: {keep: [file], remove: [file], left: [file]}.
 * `left` are other files that hold something the kept copy does not (a double
 * episode, a missing part), so they are not marked.
 */
export function keepPlan(media, fileId) {
  const labels = holdings(media);
  const groups = extraCopies(media);
  const keep = new Map();
  for (const g of groups)
    for (const v of g.versions)
      if (v.files.some((f) => f.id === fileId))
        v.files.forEach((f) => keep.set(f.id, f));
  const keptFiles = new Set([...keep.values()].map(fileKey));
  const kept = new Set();
  keep.forEach((f) => labels.get(f.id).forEach((l) => kept.add(l)));
  const remove = new Map();
  const left = new Map();
  for (const g of groups) {
    const mine = g.versions.find((v) => v.files.some((f) => keep.has(f.id)));
    if (!mine) continue;
    const lastPart = Math.max(
      0,
      ...g.versions.flatMap((v) => [...(v.parts || [])]),
    );
    for (const v of g.versions) {
      if (v === mine) continue;
      const covered = covers(mine, v, lastPart);
      for (const f of v.files) {
        if (keep.has(f.id) || keptFiles.has(fileKey(f))) continue;
        const all = [...labels.get(f.id)].every((l) => kept.has(l));
        (covered && all ? remove : left).set(f.id, f);
      }
    }
  }
  left.forEach((_, id) => remove.delete(id));
  return {
    keep: [...keep.values()],
    remove: [...remove.values()],
    left: [...left.values()],
  };
}

export const movingFiles = (media) =>
  (media.files || []).filter((f) => f.move_to && !f.to_delete);
export const doomedFiles = (media) =>
  (media.files || []).filter((f) => f.to_delete);

/** The planned moves and deletions of `list`, as CSV text for Excel. */
export function plannedCsv(list, drives) {
  const label = (id) => drives.find((d) => d.id === id)?.label || "";
  const rows = [];
  for (const m of list) {
    const labels = holdings(m);
    for (const f of m.files || []) {
      if (!f.to_delete && !f.move_to) continue;
      const held = [...(labels.get(f.id) || [])]
        .filter((l) => l !== "film")
        .map(shown);
      rows.push({
        Action: f.to_delete ? "Delete" : "Move",
        Title: m.title_english,
        Year: m.release_year || "",
        Episodes: held.join(" "),
        "Full path": f.file_path,
        "Size (bytes)": f.file_size ?? "",
        "On drive": label(f.hard_drive_id),
        "Move to": f.to_delete ? "" : label(f.move_to),
      });
    }
  }
  return { count: rows.length, csv: "\ufeff" + Papa.unparse(rows) };
}
