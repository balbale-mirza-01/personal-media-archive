// Empty data shape, used before the first load and after clearing the copy.
export function emptyDb() {
  return {
    media: [],
    genres: [],
    persons: [],
    hardDrives: [],
    tags: [],
  };
}

export function uid(prefix = "id") {
  return `${prefix}_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

// Default shape for media records created outside the form modal
// (e.g. bulk imports), so every page can assume these keys exist.
export function emptyMediaDefaults() {
  return {
    type: "movie",
    imdb_id: "",
    title_original: "",
    title_english: "",
    release_year: null,
    end_year: null,
    imdb_rating: null,
    imdb_votes: null,
    personal_rating: 0,
    runtime: null,
    languages: [],
    countries: [],
    aspect_ratio: "",
    mpa_rating: "",
    plot_summary: "",
    genre_ids: [],
    tag_ids: [],
    watch_status: "unwatched",
    watchlist_context: "alone",
    notes: "",
    parents_guide_notes: {},
    cast: [],
    crew: [],
    files: [],
    seasons: [],
  };
}

// ---- Formatting helpers ----
export function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let val = bytes;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(val >= 100 || i < 2 ? 0 : 1)} ${units[i]}`;
}

export function contextLabel(ctx) {
  return (
    {
      alone: "Alone",
      with_wife: "With Wife",
      family_with_kids: "Family with Kids",
    }[ctx] || ctx
  );
}

export function statusLabel(s) {
  return (
    {
      watched: "Watched",
      unwatched: "Unwatched",
      watching: "Watching",
      missing: "Missing",
    }[s] || s
  );
}

export function fullName(p) {
  if (!p) return "—";
  // Persons are stored with separate name parts; fall back to a single
  // `name` field (or IMDb id) so nothing ever renders as "undefined".
  const name = [p.first_name, p.last_name].filter(Boolean).join(" ").trim();
  return name || p.name || p.full_name || p.imdb_person_id || "—";
}

export function driveUsedSpace(db, driveId) {
  let used = 0;
  for (const m of db.media) {
    for (const f of m.files || []) {
      if (f.hard_drive_id === driveId) used += f.file_size || 0;
    }
  }
  return used;
}

// Bottom-up series progress
export function seriesProgress(media) {
  if (!media.seasons || !media.seasons.length)
    return { watched: 0, total: 0, pct: 0, avgRating: null };
  let watched = 0;
  let total = 0;
  let ratingSum = 0;
  let ratingCount = 0;
  for (const season of media.seasons) {
    for (const ep of season.episodes || []) {
      // Episode 0 is IMDb's un-aired entry: no file is expected, so it does
      // not count towards progress.
      if (ep.episode_number === 0) continue;
      total++;
      if (ep.watch_status === "watched") watched++;
      if (ep.imdb_rating) {
        ratingSum += ep.imdb_rating;
        ratingCount++;
      }
    }
  }
  return {
    watched,
    total,
    pct: total ? Math.round((watched / total) * 100) : 0,
    avgRating: ratingCount ? +(ratingSum / ratingCount).toFixed(1) : null,
  };
}

// Imported titles without an IMDb id carry a stand-in, "local-N".
export const imdbIdLabel = (id) =>
  /^local-\d+$/i.test(id || "") ? "No IMDb id" : id;
