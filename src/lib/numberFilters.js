// The typed filters of the catalog. Text that does not read as a value
// filters nothing, so the list does not empty while the user is typing.

/** "2025" or "2020-2026" -> {from, to}, else null. */
export function parseYears(text) {
  const m = /^\s*(\d{4})\s*(?:(?:-|–|\.\.)\s*(\d{4}))?\s*$/.exec(text || "");
  if (!m) return null;
  const a = Number(m[1]);
  const b = m[2] ? Number(m[2]) : a;
  return { from: Math.min(a, b), to: Math.max(a, b) };
}

/** "7.5", "7,5" or ">= 7.5" -> 7.5, else null. */
export function parseRating(text) {
  const clean = String(text || "")
    .replace(/^\s*>=?/, "")
    .trim()
    .replace(",", ".");
  if (!/^\d{1,2}(\.\d)?$/.test(clean)) return null;
  const value = Number(clean);
  return value <= 10 ? value : null;
}

/** "100000", "100,000", "100k" or "1.5m" -> a number, else null. */
export function parseVotes(text) {
  const clean = String(text || "")
    .replace(/^\s*>=?/, "")
    .replace(/\s|,(?=\d{3}(?!\d))/g, "") // thousands
    .replace(",", ".") // "1,5m"
    .toLowerCase();
  const m = /^(\d+(?:\.\d+)?)([km]?)$/.exec(clean);
  if (!m) return null;
  return Math.round(Number(m[1]) * { "": 1, k: 1e3, m: 1e6 }[m[2]]);
}
