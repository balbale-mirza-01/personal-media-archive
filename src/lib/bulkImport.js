// Bulk-import parsing helpers: Excel/CSV files, pasted clipboard text.
// Shared by the Catalog Import dialog and the Settings backup section.
import Papa from "papaparse";
import * as XLSX from "xlsx";

// Canonical MediaItem fields a user may map spreadsheet columns to.
export const IMPORT_FIELDS = [
  { key: "imdb_id", label: "IMDb ID (tt…)" },
  { key: "title_english", label: "Title (English)", required: true },
  { key: "title_original", label: "Title (Original)" },
  { key: "type", label: "Type (movie/series)" },
  { key: "release_year", label: "Release Year" },
  { key: "end_year", label: "End Year" },
  { key: "runtime", label: "Runtime (min)" },
  { key: "imdb_rating", label: "IMDb Rating" },
  { key: "imdb_votes", label: "IMDb Votes" },
  { key: "personal_rating", label: "Personal Rating" },
  { key: "mpa_rating", label: "MPA Rating" },
  { key: "aspect_ratio", label: "Aspect Ratio" },
  { key: "languages", label: "Languages (comma-sep)" },
  { key: "countries", label: "Countries (comma-sep)" },
  { key: "plot_summary", label: "Plot Summary" },
  { key: "watch_status", label: "Watch Status" },
  { key: "watchlists", label: "Watchlists (; separated)" },
  { key: "notes", label: "Notes" },
  { key: "genres", label: "Genres (; or , separated)" },
  { key: "tags", label: "Tags (; or , separated)" },
];

// Fuzzy header → field mapping so common exports auto-map without user input.
const HEADER_HINTS = {
  imdbid: "imdb_id",
  imdb_id: "imdb_id",
  tt: "imdb_id",
  title: "title_english",
  english: "title_english",
  name: "title_english",
  original: "title_original",
  originaltitle: "title_original",
  genre: "genres",
  tag: "tags",
  type: "type",
  year: "release_year",
  releaseyear: "release_year",
  endyear: "end_year",
  runtime: "runtime",
  rating: "imdb_rating",
  votes: "imdb_votes",
  personalrating: "personal_rating",
  mpa: "mpa_rating",
  certificate: "mpa_rating",
  aspect: "aspect_ratio",
  language: "languages",
  country: "countries",
  plot: "plot_summary",
  status: "watch_status",
  context: "watchlists",
  watchlist: "watchlists",
  watchlists: "watchlists",
  watchlistcontext: "watchlists",
  notes: "notes",
};

export function guessMapping(headers) {
  const used = new Set();
  const map = {};
  for (const h of headers) {
    const norm = String(h || "")
      .toLowerCase()
      .replace(/[^a-z0-9]/g, "");
    const field =
      HEADER_HINTS[norm] ||
      IMPORT_FIELDS.find((f) => f.key.replace(/_/g, "") === norm)?.key;
    if (field && !used.has(field)) {
      used.add(field);
      map[h] = field;
    }
  }
  return map;
}

// Convert parsed rows ({header: value}) into partial MediaItem objects. Cells
// are sent as written: the server reads them and reports the ones it cannot
// use. Every row is kept, so row numbers in its report match the file.
export function mapRowsToMedia(rows, mapping) {
  return rows.map((row) => {
    const media = {};
    for (const [header, field] of Object.entries(mapping)) {
      if (!field) continue;
      const raw = row[header];
      const value = typeof raw === "string" ? raw.trim() : raw;
      if (value !== "" && value != null) media[field] = value;
    }
    return media;
  });
}

// Read an .xlsx/.xls/.csv File into { headers, rows }.
export async function parseSpreadsheetFile(file) {
  if (/\.csv$/i.test(file.name) || file.type === "text/csv") {
    return new Promise((resolve, reject) => {
      Papa.parse(file, {
        header: true,
        skipEmptyLines: true,
        complete: (res) =>
          resolve({
            headers: res.meta.fields || [],
            rows: res.data.filter((r) =>
              Object.values(r).some((v) => String(v ?? "").trim()),
            ),
          }),
        error: reject,
      });
    });
  }
  const buf = await file.arrayBuffer();
  const wb = XLSX.read(buf, { type: "array" });
  const sheet = wb.Sheets[wb.SheetNames[0]];
  const json = XLSX.utils.sheet_to_json(sheet, { defval: "" });
  const headers = json.length ? Object.keys(json[0]) : [];
  return { headers, rows: json };
}

// Parse pasted clipboard text (TSV from Excel copy, or CSV).
export function parseClipboardText(text) {
  const res = Papa.parse(text.trim(), {
    header: true,
    skipEmptyLines: true,
    dynamicTyping: false,
  });
  return {
    headers: res.meta.fields || [],
    rows: res.data.filter((r) =>
      Object.values(r).some((v) => String(v ?? "").trim()),
    ),
  };
}

// The catalog as CSV, with headers that Import maps back by itself. The three
// file columns are for reading only: files are added with Library > Scan.
export function catalogToCsv(db) {
  const names = (list, ids) =>
    (ids || [])
      .map((id) => (list || []).find((x) => String(x.id) === String(id))?.name)
      .filter(Boolean)
      .join("; ");
  const rows = db.media.map((m) => {
    const file = m.files?.[0];
    return {
      "IMDb ID": m.imdb_id,
      Title: m.title_english,
      "Original Title": m.title_original,
      Type: m.type,
      Year: m.release_year,
      "End Year": m.end_year,
      "IMDb Rating": m.imdb_rating,
      "IMDb Votes": m.imdb_votes,
      "Personal Rating": m.personal_rating || "",
      Runtime: m.runtime,
      MPA: m.mpa_rating,
      "Aspect Ratio": m.aspect_ratio,
      Languages: (m.languages || []).join("; "),
      Countries: (m.countries || []).join("; "),
      Plot: m.plot_summary,
      Status: m.watch_status,
      Watchlists: names(
        db.watchlists,
        (m.watchlist_entries || []).map((e) => e.watchlist),
      ),
      Notes: m.notes,
      Genres: names(db.genres, m.genre_ids),
      Tags: names(db.tags, m.tag_ids),
      "Hard Drive": file
        ? db.hardDrives.find((h) => h.id === file.hard_drive_id)?.label
        : "",
      Quality:
        file?.version_tag?.match(/(4K|2160p|1080p|720p|480p|UHD)/i)?.[1] || "",
      "File Path": file?.file_path,
    };
  });
  // The leading mark makes Excel read the file as UTF-8.
  return "\uFEFF" + Papa.unparse(rows);
}
