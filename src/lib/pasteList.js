// The review rows of a pasted list: what each line can become, and what is
// sent to be saved.

/** The pasted text as lines, each once. */
export function pastedLines(text) {
  const seen = new Set();
  return text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => {
      const key = l.toLowerCase();
      if (!l || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
}

const describe = (title, year, type) =>
  `${title}${year ? ` (${year})` : ""} · ${type === "series" ? "series" : "movie"}`;

// The id the user pasted, as opposed to one a search proposed.
const idOfLine = (row) =>
  /tt\d{7,10}/i.test(row.line) ? row.imdb_id : "";

/** [{value, label}] of the choices for one matched line. */
export function choices(row) {
  const list = [];
  if (row.item_id && !row.options.some((o) => o.id === row.item_id))
    list.push({
      value: `item:${row.item_id}`,
      label: `In catalog: ${row.item_title}`,
    });
  row.options.forEach((o) =>
    list.push({
      value: `item:${o.id}`,
      label: `In catalog: ${describe(o.title, o.year, o.media_type)}`,
    }),
  );
  row.candidates.forEach((c) => {
    if (c.item_id && c.item_id === row.item_id) return;
    list.push({
      value: `imdb:${c.imdb_id}`,
      label: `${c.item_id ? "In catalog" : "IMDb"}: ${describe(c.title, c.year, c.media_type)}`,
    });
  });
  if (!row.item_id)
    list.push({
      value: "new",
      label: idOfLine(row)
        ? `New placeholder with ${idOfLine(row)}`
        : "New placeholder (not matched)",
    });
  list.push({ value: "skip", label: "Leave out" });
  return list;
}

/** The first choice of a row; "" means the user has to choose. */
export function startChoice(row) {
  if (row.item_id) return `item:${row.item_id}`;
  if (row.options.length > 1) return "";
  if (row.imdb_id && row.candidates.some((c) => c.imdb_id === row.imdb_id))
    return `imdb:${row.imdb_id}`;
  return "new";
}

/** A word or two on how sure the match is. */
export function rowState(row) {
  if (row.choice === "skip") return { tone: "slate", text: "Left out" };
  if (row.typedId.trim()) return { tone: "teal", text: "Your IMDb id" };
  if (row.choice === "") return { tone: "amber", text: "Choose one" };
  if (row.choice.startsWith("item:"))
    return { tone: "teal", text: "In catalog" };
  if (row.choice.startsWith("imdb:"))
    return { tone: "blue", text: "IMDb match" };
  if (row.error) return { tone: "amber", text: row.error };
  return {
    tone: "amber",
    text: row.candidates.length ? "Check the results" : "Not matched",
  };
}

/** What to send for the row, or null to leave it out. */
export function toSave(row) {
  if (row.choice === "skip") return null;
  const id = row.typedId.trim();
  // A suggestion that was passed over must not name the new title.
  const own = { title: row.typed_title, year: row.typed_year };
  if (id)
    return {
      ...own,
      imdb_id: id,
      media_type: row.media_type,
    };
  const [kind, value] = row.choice.split(":");
  if (kind === "item") return { item_id: value };
  if (kind === "imdb") {
    const c = row.candidates.find((x) => x.imdb_id === value);
    if (c.item_id) return { item_id: c.item_id };
    return {
      title: c.title,
      year: c.year,
      imdb_id: c.imdb_id,
      media_type: c.media_type,
    };
  }
  return {
    ...(idOfLine(row) ? { title: row.title, year: row.year } : own),
    imdb_id: idOfLine(row),
    media_type: row.media_type,
  };
}
