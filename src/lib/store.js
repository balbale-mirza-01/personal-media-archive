const DB_KEY = "mkbs_db_v1";

// Empty local store shape — used when nothing has been persisted yet. The
// real data lives in the backend; the local copy is only an offline cache
// (see "Sync Local Copy With Backend" on the Settings page).
export function emptyDb() {
  return {
    media: [],
    genres: [],
    persons: [],
    hardDrives: [],
    tags: [],
  };
}

export function loadDB() {
  try {
    const raw = localStorage.getItem(DB_KEY);
    if (raw) return JSON.parse(raw);
  } catch (e) {
    // ignore corrupt storage
  }
  return emptyDb();
}

export function saveDB(db) {
  try {
    localStorage.setItem(DB_KEY, JSON.stringify(db));
  } catch (e) {
    // storage may be full or unavailable
  }
}

export function resetDB() {
  localStorage.removeItem(DB_KEY);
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

// ---- Filename parsing for the scan simulator ----
export function parseFilename(filename) {
  const clean = filename
    .replace(/\.[a-z0-9]+$/i, "")
    .replace(/[._]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  const yearMatch = clean.match(/\b(19\d{2}|20\d{2})\b/);
  const seasonMatch =
    clean.match(/S(\d{1,2})E(\d{1,2})/i) ||
    clean.match(/Season[\s-]?(\d{1,2})\s*Episode\s*(\d{1,2})/i);
  const qualityMatch = clean.match(/\b(4K|2160p|1080p|720p|480p|UHD)\b/i);
  const sourceMatch = clean.match(
    /\b(BluRay|BRRip|WEB-DL|WEBRip|AMZN|NTb|playHD|HDTV|HDRip)\b/i,
  );

  let title = clean;
  let year = yearMatch ? parseInt(yearMatch[1], 10) : null;
  if (yearMatch) title = clean.slice(0, clean.indexOf(yearMatch[1])).trim();
  if (seasonMatch) {
    const idx = clean.toUpperCase().indexOf("S" + seasonMatch[1]);
    if (idx > 0) title = clean.slice(0, idx).trim();
  }
  title = title
    .replace(
      /\b(4K|2160p|1080p|720p|480p|UHD|BluRay|BRRip|WEB-DL|WEBRip|AMZN|NTb|playHD|HDTV|HDRip|DDP?5?1?|x264|x265|HEVC|HDR|10bit|Atmos)\b/gi,
      "",
    )
    .replace(/\s+/g, " ")
    .trim();

  return {
    raw: filename,
    title: title || clean,
    year,
    isSeries: !!seasonMatch,
    season: seasonMatch ? parseInt(seasonMatch[1], 10) : null,
    episode: seasonMatch ? parseInt(seasonMatch[2], 10) : null,
    quality: qualityMatch ? qualityMatch[1].toUpperCase() : null,
    source: sourceMatch ? sourceMatch[1] : null,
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
