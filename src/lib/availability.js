// How much of a title is on the drives, worked out from its file records.
// A file a scan marked missing does not count; one on an unplugged drive does.
import Papa from "papaparse";
import { isOnDisk, mapEpisodeFiles } from "./episodeFiles";

export const AVAILABILITY = [
  { value: "complete", label: "Complete" },
  { value: "partial", label: "Partial" },
  { value: "none", label: "Not available" },
];

// Matches the backend: episode 0 is un-aired, a wider range is a misreading.
const UNAIRED_EPISODE = 0;
const MAX_SPAN = 10;

const pad = (n) => String(n).padStart(2, "0");

function localToday() {
  const d = new Date();
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * {state, have, total, lost, missing: [{season, episode}], unfetched: [season]}
 * `total` is null when IMDb's episode count is unknown. `missing` can only name
 * episodes of seasons whose episode list was fetched.
 */
export function availability(media) {
  const files = media.files || [];
  let lost = files.length > 0 && !isOnDisk(files);
  if (media.type !== "series") {
    // A film split in parts is not complete when one of the parts is gone.
    const here = files.filter((f) => !f.missing_since);
    const lostPart =
      !here.some((f) => !f.is_multi_part) &&
      files.some(
        (f) =>
          f.is_multi_part &&
          f.missing_since &&
          !here.some((h) => h.part_number === f.part_number),
      );
    const has = here.length > 0 && !lostPart;
    lost = lost || lostPart;
    return {
      state: has ? "complete" : "none",
      have: has ? 1 : 0,
      total: 1,
      lost,
      missing: [],
      unfetched: [],
    };
  }

  const today = localToday();
  const { byEpisode } = mapEpisodeFiles(media);
  // Specials (season 0) are not part of IMDb's episode count.
  const seasons = (media.seasons || []).filter((s) => s.season_number > 0);
  // Until a season is fetched its list may hold only the episodes that have
  // files. A series typed in by hand has no list to fetch: its own is it.
  const byHand = !/^tt/.test(media.imdb_id) && media.episodes_total == null;
  const loaded = new Set(); // season numbers with episode rows
  const unfetched = [];
  const missing = [];
  let have = 0;
  let counted = 0;
  let unaired = 0;
  for (const season of seasons) {
    const known =
      season.episodes_synced_at || (byHand && season.episodes?.length);
    if (!known) unfetched.push(season.season_number);
    if (!season.episodes?.length) continue;
    loaded.add(season.season_number);
    for (const e of season.episodes) {
      if (e.episode_number === UNAIRED_EPISODE) continue;
      const onDisk = isOnDisk(byEpisode.get(e.id));
      if (!onDisk && e.air_date && e.air_date > today) {
        unaired++;
        continue;
      }
      counted++;
      if (onDisk) have++;
      else
        missing.push({
          season: season.season_number,
          episode: e.episode_number,
        });
    }
  }

  // Files of a season whose list was never fetched still say what they hold.
  const extra = new Set();
  for (const f of files) {
    const first = f.episode_number;
    if (f.missing_since || !(f.season_number > 0) || !(first > 0)) continue;
    if (loaded.has(f.season_number)) continue;
    const last = f.last_episode_number;
    const end =
      last != null && last > first && last < first + MAX_SPAN ? last : first;
    for (let n = first; n <= end; n++) extra.add(`${f.season_number}x${n}`);
  }
  have += extra.size;

  const allLoaded = seasons.length > 0 && !unfetched.length;
  let total = counted;
  if (!allLoaded) {
    total =
      media.episodes_total != null
        ? Math.max(media.episodes_total - unaired, counted, have)
        : null;
  }
  missing.sort((a, b) => a.season - b.season || a.episode - b.episode);
  let state = "partial";
  if (!have) state = "none";
  else if (total != null && have >= total) state = "complete";
  return { state, have, total, lost, missing, unfetched };
}

/** "S02E03-E08, E10; S03E01" */
export function missingText(missing) {
  const seasons = new Map();
  for (const { season, episode } of missing) {
    const runs = seasons.get(season) || [];
    const last = runs[runs.length - 1];
    if (last && episode === last[1] + 1) last[1] = episode;
    else runs.push([episode, episode]);
    seasons.set(season, runs);
  }
  return [...seasons]
    .map(([season, runs]) => {
      const parts = runs.map(([a, b]) =>
        a === b ? `E${pad(a)}` : `E${pad(a)}-E${pad(b)}`,
      );
      return `S${pad(season)}${parts.join(", ")}`;
    })
    .join("; ");
}

/** The titles of `list` that are not complete, as CSV text for Excel. */
export function procurementCsv(list) {
  const rows = [];
  for (const m of list) {
    const a = availability(m);
    if (a.state === "complete") continue;
    const notes = [];
    if (a.lost) notes.push("files missing on drive");
    if (m.type === "series") {
      if (!(m.seasons || []).length) notes.push("seasons not fetched");
      else if (a.unfetched.length)
        notes.push(`seasons not fetched: ${a.unfetched.join(", ")}`);
    }
    rows.push({
      Title: m.title_english,
      "Original Title": m.title_original,
      Type: m.type,
      Year: m.release_year,
      "IMDb ID": /^tt/.test(m.imdb_id) ? m.imdb_id : "",
      Availability: AVAILABILITY.find((x) => x.value === a.state).label,
      Have: a.have,
      Total: a.total ?? "?",
      "Missing Episodes": missingText(a.missing),
      Note: notes.join("; "),
    });
  }
  return { count: rows.length, csv: "\uFEFF" + Papa.unparse(rows) };
}
