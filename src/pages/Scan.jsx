import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ScanSearch,
  ClipboardPaste,
  Loader2,
  CheckCircle2,
  AlertTriangle,
  ExternalLink,
  RefreshCw,
  KeyRound,
  ChevronDown,
  ChevronRight,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useStore } from "@/lib/StoreContext";
import { uid } from "@/lib/store";
import { scanApi } from "@/api/endpoints";
import { cn } from "@/lib/utils";
import { ImdbCredentialsPanel } from "@/components/ImdbCredentialsPanel";

const IMDB_ID_RE = /^tt\d{7,10}$/i;

const MAX_LINES = 500;
// The pause between lines, so IMDb is not asked too fast.
const LINE_PAUSE_MS = 300;

const STATUS_WORD = {
  verified_id: "verified id",
  auto_matched: "auto matched",
  needs_review: "needs review",
  no_match: "no match",
};

const rowText = (r) =>
  `${r.query}: ${STATUS_WORD[r.status] || r.status}` +
  (r.status !== "no_match" && r.match_title
    ? `, ${r.match_title}${r.match_year ? ` (${r.match_year})` : ""}`
    : "");

const totals = (rows) => ({
  total: rows.length,
  auto_matched: rows.filter((r) => r.status === "auto_matched").length,
  verified_id: rows.filter((r) => r.status === "verified_id").length,
  needs_review: rows.filter((r) => r.status === "needs_review").length,
  no_match: rows.filter((r) => r.status === "no_match").length,
});

// Placeholder text only — shows the accepted line formats in the bulk textarea.
const SAMPLE_BULK = [
  "tt10370710",
  "https://www.imdb.com/title/tt0133093/",
  "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv",
  "Dune (2021)",
  "Breaking.Bad.S01E03.720p.WEB-DL.x264-NTb.mkv",
].join("\n");

// ---------- small presentational helpers ----------
function StatusBadge({ status }) {
  const map = {
    verified_id: [
      "Verified ID",
      "bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-400",
    ],
    auto_matched: [
      "Auto Matched",
      "bg-teal-50 text-teal-600 dark:bg-teal-500/10 dark:text-teal-400",
    ],
    needs_review: [
      "Needs Review",
      "bg-amber-50 text-amber-600 dark:bg-amber-500/10 dark:text-amber-400",
    ],
    no_match: [
      "No Match",
      "bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-400",
    ],
    manual: [
      "Manual ID",
      "bg-sky-50 text-sky-600 dark:bg-sky-500/10 dark:text-sky-400",
    ],
    selected: [
      "Selected",
      "bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400",
    ],
  };
  const [label, cls] = map[status] || ["—", "bg-slate-100 text-slate-500"];
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap",
        cls,
      )}
    >
      {label}
    </span>
  );
}

function ConfPill({ value }) {
  if (!value) return <span className="text-xs text-slate-400">—</span>;
  const pct = Math.round(value * 100);
  const tone =
    pct >= 90
      ? "text-emerald-600"
      : pct >= 60
        ? "text-amber-600"
        : "text-rose-600";
  return (
    <span className={cn("text-xs font-semibold tabular-nums", tone)}>
      {pct}%
    </span>
  );
}

// Map one backend bulk-match row -> local editable match row.
function rowToMatch(r) {
  const candidates = (r.candidates || []).map((c) => ({
    imdb_id: c.imdb_id,
    title: c.title,
    year: c.year,
    type: c.media_type === "series" ? "series" : "movie",
    poster_url: c.poster_url || "",
  }));
  let status = "needs_review";
  let confirmed = false;
  let chosenId = r.imdb_id || "";
  if (r.status === "verified_id") {
    status = "verified_id";
    confirmed = true;
  } else if (r.status === "auto_matched") {
    status = "auto_matched";
    confirmed = true;
  } else if (r.status === "no_match") {
    status = "no_match";
    chosenId = "";
  }
  return {
    id: uid("mrow"),
    query: r.query || "",
    parsed_title: r.parsed_title || "",
    year: r.year ?? null,
    kind: r.kind || "title",
    files: r.files || [],
    status,
    confirmed,
    confidence: r.confidence || 0,
    chosen_id: chosenId,
    candidates,
    manual_id: "",
  };
}

export default function Scan() {
  const { db, readOnly, refresh } = useStore();
  // ----- US3: batch list + review table state -----
  const [bulkText, setBulkText] = useState(SAMPLE_BULK);
  const [matching, setMatching] = useState(false);
  const [progress, setProgress] = useState(""); // "3 of 20"
  const [stopping, setStopping] = useState(false);
  const stopRef = useRef(false);
  // Matching results are lost with the page, so matching ends with it. An
  // import carries on: what it saves is kept.
  const leftRef = useRef(false);
  useEffect(() => {
    leftRef.current = false;
    return () => {
      leftRef.current = true;
    };
  }, []);
  const [matchError, setMatchError] = useState("");
  const [summary, setSummary] = useState(null);
  const [rows, setRows] = useState([]);
  const [manualEdits, setManualEdits] = useState({}); // rowId -> tt id text
  const [notice, setNotice] = useState(null); // {kind:'ok'|'err', msg}

  // ----- US1: import state -----
  const [importing, setImporting] = useState(false);
  const [log, setLog] = useState([]);
  // Keep the newest log line in view.
  const logRef = useRef(null);
  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [log]);

  // ----- IMDb connection: opens by itself when IMDb blocks a request -----
  const [imdbOpen, setImdbOpen] = useState(false);
  const [blocked, setBlocked] = useState(false);

  const appendLog = (msg) =>
    setLog((l) => [
      ...l,
      { id: uid("log"), msg, time: new Date().toLocaleTimeString() },
    ]);

  const markBlocked = (msg) => {
    setBlocked(true);
    setImdbOpen(true);
    appendLog(msg);
  };
  const isBlockedError = (err) => err?.payload?.code === "imdb_blocked";

  const notify = (kind, msg) => {
    setNotice({ kind, msg });
    setTimeout(() => setNotice((n) => (n && n.msg === msg ? null : n)), 6000);
  };

  // ================= User Story 3 — batch query processing & matching =================
  const stop = () => {
    stopRef.current = true;
    setStopping(true);
  };
  const resetStop = () => {
    stopRef.current = false;
    setStopping(false);
  };

  // One line per request, so the table and the log fill as answers arrive.
  async function runBatchMatch() {
    const lines = bulkText
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean);
    if (!lines.length) {
      setMatchError(
        "Enter at least one line (IMDb id, URL, title or filename).",
      );
      return;
    }
    if (lines.length > MAX_LINES) {
      setMatchError(`Too many lines (at most ${MAX_LINES} per batch).`);
      return;
    }
    setMatchError("");
    setMatching(true);
    resetStop();
    setRows([]);
    setSummary(null);
    setManualEdits({});
    appendLog(`Batch match started: ${lines.length} line(s).`);
    const done = [];
    let blockedNow = false;
    try {
      for (
        let i = 0;
        i < lines.length && !stopRef.current && !leftRef.current;
      ) {
        // After a block, the rest go together: the server then stops asking
        // IMDb for title pages once one is refused.
        const chunk = blockedNow ? lines.slice(i) : [lines[i]];
        setProgress(`${i + 1} of ${lines.length}`);
        const data = await scanApi.bulkMatch(chunk, LINE_PAUSE_MS);
        const answers = data.rows || [];
        done.push(...answers);
        setRows((rs) => [...rs, ...answers.map(rowToMatch)]);
        setSummary(totals(done));
        answers.forEach((r, n) =>
          appendLog(`${i + n + 1}/${lines.length} ${rowText(r)}`),
        );
        if (data.summary?.blocked && !blockedNow) {
          blockedNow = true;
          markBlocked(
            "IMDb blocked the title lookup. Add a fresh token (IMDb connection) before importing.",
          );
        }
        i += chunk.length;
        if (i < lines.length && !stopRef.current)
          await new Promise((wake) => setTimeout(wake, LINE_PAUSE_MS));
      }
      const t = totals(done);
      appendLog(
        `Batch match ${done.length < lines.length ? `stopped at ${done.length} of ${lines.length}` : "done"}: ` +
          `${t.auto_matched} auto, ${t.verified_id} verified, ` +
          `${t.needs_review} review, ${t.no_match} unmatched.`,
      );
    } catch (err) {
      setMatchError(err.message || "Batch matching failed.");
      appendLog(
        `Batch match failed after ${done.length} of ${lines.length}: ${err.message}`,
      );
      if (isBlockedError(err)) markBlocked("IMDb blocked the request.");
    } finally {
      setMatching(false);
      setProgress("");
    }
  }

  const updateRow = (id, patch) =>
    setRows((rs) => rs.map((r) => (r.id === id ? { ...r, ...patch } : r)));

  const onPickCandidate = (row, imdbId) => {
    const cand = row.candidates.find((c) => c.imdb_id === imdbId);
    if (!cand) return;
    updateRow(row.id, {
      chosen_id: imdbId,
      status: "selected",
      confirmed: true,
      confidence: 1,
      matchTitle: cand.title,
      matchYear: cand.year,
    });
    appendLog(
      `Selected candidate ${imdbId} (${cand.title}) for "${row.query}"`,
    );
  };

  const onManualId = (row, value) => {
    setManualEdits((m) => ({ ...m, [row.id]: value }));
    const v = value.trim();
    if (IMDB_ID_RE.test(v)) {
      updateRow(row.id, {
        chosen_id: v,
        status: "manual",
        confirmed: true,
        confidence: 1,
        matchTitle: row.candidates.find((c) => c.imdb_id === v)?.title || v,
      });
    } else {
      updateRow(row.id, { chosen_id: "", confirmed: false });
    }
  };

  const confirmAllHigh = () =>
    setRows((rs) =>
      rs.map((r) =>
        (r.status === "auto_matched" || r.status === "verified_id") &&
        !r.confirmed
          ? { ...r, confirmed: true }
          : r,
      ),
    );

  const confirmedRows = useMemo(
    () => rows.filter((r) => r.confirmed && r.chosen_id),
    [rows],
  );

  // ================= User Story 1 — bulk import via /ingest/ =================
  async function importConfirmed() {
    if (!confirmedRows.length) return;
    setImporting(true);
    resetStop();
    const queue = confirmedRows;
    appendLog(
      `Importing ${queue.length} confirmed item(s) via IMDb scrape… ` +
        `IMDb is asked slowly, about 3 seconds per title, so this takes ` +
        `about ${Math.max(1, Math.ceil((queue.length * 3) / 60))} minute(s).`,
    );
    const results = [];
    let ok = 0;
    let blockedNow = false;
    let failure = null;
    // One title per request, so each result is logged as soon as it is known.
    for (let i = 0; i < queue.length && !blockedNow && !stopRef.current; i++) {
      const row = queue[i];
      setProgress(`${i + 1} of ${queue.length}`);
      try {
        const data = await scanApi.ingest([toSelection(row)]);
        const [result] = data.results || [];
        if (!result) continue;
        results.push(result);
        const name =
          row.candidates.find((c) => c.imdb_id === row.chosen_id)?.title ||
          row.query;
        const count = `${i + 1}/${queue.length}`;
        if (result.status === "ok") {
          ok += 1;
          appendLog(`${count} Imported ${result.imdb_id} (${name}).`);
          // Only a row that was really imported leaves the table.
          setRows((rs) => rs.filter((r) => r.id !== row.id));
        } else {
          appendLog(
            `${count} Import error ${result.imdb_id}${result.error_code ? ` (${result.error_code})` : ""}: ${result.error}`,
          );
        }
        (result.warnings || []).forEach((w) =>
          appendLog(`Warning ${result.imdb_id}: ${w}`),
        );
        blockedNow = Boolean(data.blocked);
      } catch (err) {
        failure = err;
        break;
      }
    }
    const left = queue.length - results.length;
    try {
      if (failure) {
        appendLog(`Import failed: ${failure.message}`);
        if (isBlockedError(failure)) markBlocked("IMDb blocked the request.");
      }
      appendLog(
        `Import done: ${ok}/${queue.length} succeeded` +
          (left ? `, ${left} not tried.` : "."),
      );
      if (blockedNow)
        markBlocked(
          "IMDb blocked the request. Add a fresh token, then import the remaining rows again.",
        );
      notify(
        ok === queue.length ? "ok" : "err",
        ok === queue.length
          ? `Successfully imported ${ok} item(s) into the catalog.`
          : blockedNow
            ? `Imported ${ok} item(s). IMDb blocked the rest: add a fresh token, then import them again.`
            : failure
              ? `Import failed after ${ok} item(s): ${failure.message}`
              : `Imported ${ok} of ${queue.length} item(s) (see activity log).`,
      );
      if (ok) await refresh();
    } catch (err) {
      appendLog(`Reloading the catalog failed: ${err.message}`);
    } finally {
      setImporting(false);
      setProgress("");
    }
  }

  function toSelection(r) {
    const kind =
      r.kind === "episode"
        ? "series"
        : r.candidates.find((c) => c.imdb_id === r.chosen_id)?.type === "series"
          ? "series"
          : "movie";
    const files = (r.files || []).map((f) => ({
      file_path: f.relPath || f.name,
      file_name: f.name,
      file_size_bytes: f.size,
    }));
    const sel = {
      imdb_id: r.chosen_id,
      kind,
      title_guess: r.parsed_title || undefined,
      year: r.year || undefined,
    };
    // Only a line that names an episode (S01E02) creates one. A series
    // without it just gets the empty seasons IMDb lists.
    const epNums = r.query.match(/S(\d{1,2})E(\d{1,3})/i);
    if (kind === "series" && epNums) {
      const season = parseInt(epNums[1], 10);
      const episode = parseInt(epNums[2], 10);
      sel.seasons = [{ season, episodes: [{ episode, files }] }];
    } else {
      sel.files = files;
    }
    return sel;
  }
  const driveOptions = db.hardDrives || [];

  if (readOnly) {
    return (
      <div className="rounded-xl border border-border bg-card p-6 text-sm">
        <h2 className="font-semibold text-foreground mb-1">
          Scanning and importing need the backend
        </h2>
        <p className="text-slate-500 dark:text-slate-400">
          The app is showing the read-only offline copy. Reconnect to the
          backend to scan folders, match titles on IMDb or import them.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="rounded-lg bg-teal-50 p-2 text-teal-600 dark:bg-teal-500/10 dark:text-teal-400">
            <ScanSearch className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-foreground">
              Scan &amp; Bulk Import
            </h1>
            <p className="text-sm text-slate-500 dark:text-slate-400">
              Batch-match mixed lists against IMDb, review matches, then import.
              To scan a drive, use{" "}
              <Link to="/library?tab=scan" className="text-teal-600 underline">
                Library → Scan
              </Link>
              .
            </p>
          </div>
        </div>
        {notice && (
          <div
            role="status"
            className={cn(
              "flex items-center gap-2 rounded-lg border px-3 py-2 text-sm font-medium",
              notice.kind === "ok"
                ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400"
                : "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-400",
            )}
          >
            {notice.kind === "ok" ? (
              <CheckCircle2 className="h-4 w-4" />
            ) : (
              <AlertTriangle className="h-4 w-4" />
            )}
            {notice.msg}
          </div>
        )}
      </div>

      {blocked && (
        <div
          role="alert"
          className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300"
        >
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span className="flex-1">
            IMDb blocked the request. Add a fresh token below, then import
            again. Titles that were not tried are still in the review table.
          </span>
          <button
            onClick={() => setBlocked(false)}
            className="rounded-md border border-amber-300 px-2.5 py-1 text-xs font-medium hover:bg-amber-100 dark:border-amber-500/40 dark:hover:bg-amber-500/20"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* IMDb connection (collapsible) */}
      <section className="rounded-xl border border-border bg-card">
        <button
          onClick={() => setImdbOpen((o) => !o)}
          className="flex w-full items-center gap-2 px-5 py-3 text-left font-semibold text-foreground"
        >
          {imdbOpen ? (
            <ChevronDown className="h-4 w-4 text-slate-400" />
          ) : (
            <ChevronRight className="h-4 w-4 text-slate-400" />
          )}
          <KeyRound className="h-4 w-4 text-teal-600" /> IMDb connection
        </button>
        {imdbOpen && (
          <div className="border-t border-border p-5">
            <ImdbCredentialsPanel />
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        {/* ---------- Left column: bulk list ---------- */}
        <div className="space-y-6">
          {/* Bulk List */}
          <section className="rounded-xl border border-border bg-card p-5">
            <h3 className="mb-1 flex items-center gap-2 font-semibold text-foreground">
              <ClipboardPaste className="h-4 w-4 text-teal-600" /> Bulk Query
              List
            </h3>
            <p className="mb-3 text-xs text-slate-500 dark:text-slate-400">
              One item per line: IMDb id (<code>tt#######</code>), IMDb URL,
              clean title (+year) or messy filename.
            </p>
            <textarea
              value={bulkText}
              onChange={(e) => setBulkText(e.target.value)}
              rows={8}
              spellCheck={false}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-teal-500/40"
              placeholder={SAMPLE_BULK}
            />
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button
                onClick={() => runBatchMatch()}
                disabled={matching || importing}
                className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
              >
                {matching ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <ScanSearch className="h-4 w-4" />
                )}
                Run Batch Match
              </button>
              <button
                onClick={() => setBulkText(SAMPLE_BULK)}
                className="rounded-lg border border-border px-3 py-2 text-sm text-slate-600 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                Load Sample
              </button>
              {driveOptions.length > 0 && (
                <span className="ml-auto text-[11px] text-slate-400">
                  Files link to drives by mount path at import time.
                </span>
              )}
            </div>
            {matchError && (
              <p className="mt-2 flex items-center gap-1.5 text-xs font-medium text-rose-600">
                <AlertTriangle className="h-3.5 w-3.5" /> {matchError}
              </p>
            )}
          </section>
        </div>

        {/* ---------- Right column: review table + import ---------- */}
        <div className="space-y-6">
          <section className="rounded-xl border border-border bg-card p-5">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-semibold text-foreground">Match Review</h3>
              {summary && (
                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                    Total {summary.total}
                  </span>
                  <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-600 dark:bg-emerald-500/10">
                    Auto {summary.auto_matched + summary.verified_id}
                  </span>
                  <span className="rounded-full bg-amber-50 px-2 py-0.5 text-amber-600 dark:bg-amber-500/10">
                    Review {summary.needs_review}
                  </span>
                  <span className="rounded-full bg-rose-50 px-2 py-0.5 text-rose-600 dark:bg-rose-500/10">
                    Unmatched {summary.no_match}
                  </span>
                </div>
              )}
            </div>

            {(matching || importing) && (
              <div
                role="status"
                className="mb-3 flex flex-wrap items-center gap-3 text-sm text-slate-500"
              >
                <Loader2 className="h-5 w-5 animate-spin text-teal-600" />
                {matching ? "Matching" : "Importing"} {progress}…
                <button
                  onClick={stop}
                  disabled={stopping}
                  className="rounded-md border border-border px-2.5 py-1 text-xs font-medium disabled:opacity-50"
                >
                  {stopping ? "Stopping…" : "Stop"}
                </button>
              </div>
            )}

            {!matching && !rows.length && (
              <p className="py-12 text-center text-sm text-slate-400">
                No batch results yet. Paste a bulk list, then run the matcher.
              </p>
            )}

            {rows.length > 0 && (
              <>
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full min-w-[720px] text-left text-xs">
                    <thead className="bg-slate-50 text-slate-500 dark:bg-slate-800 dark:text-slate-400">
                      <tr>
                        <th className="px-3 py-2 font-medium">✓</th>
                        <th className="px-3 py-2 font-medium">
                          Query / Filename
                        </th>
                        <th className="px-3 py-2 font-medium">
                          Suggested Match
                        </th>
                        <th className="px-3 py-2 font-medium">
                          IMDb ID / Link
                        </th>
                        <th className="px-3 py-2 font-medium">Conf.</th>
                        <th className="px-3 py-2 font-medium">Status</th>
                        <th className="px-3 py-2 font-medium">Fix</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border align-top">
                      {rows.map((r) => {
                        const chosen = r.candidates.find(
                          (c) => c.imdb_id === r.chosen_id,
                        );
                        const suggested =
                          chosen?.title || r.candidates[0]?.title || "";
                        const suggestedYear =
                          chosen?.year ?? r.candidates[0]?.year ?? r.year;
                        return (
                          <tr
                            key={r.id}
                            className="hover:bg-slate-50/60 dark:hover:bg-slate-800/40"
                          >
                            <td className="px-3 py-2">
                              <input
                                type="checkbox"
                                checked={Boolean(r.confirmed)}
                                disabled={r.status === "no_match"}
                                onChange={(e) =>
                                  updateRow(r.id, {
                                    confirmed: e.target.checked,
                                  })
                                }
                                className="h-4 w-4 accent-teal-600 disabled:opacity-30"
                                aria-label={`Confirm ${r.query}`}
                              />
                            </td>
                            <td className="max-w-[200px] px-3 py-2">
                              <div
                                className="truncate font-medium text-foreground"
                                title={r.query}
                              >
                                {r.query}
                              </div>
                              <div className="truncate text-[11px] text-slate-400">
                                parsed: “{r.parsed_title}”
                                {r.year ? ` (${r.year})` : ""}
                              </div>
                            </td>
                            <td className="px-3 py-2 text-foreground">
                              {suggested ? (
                                <>
                                  <div>{suggested}</div>
                                  <div className="text-[11px] text-slate-400">
                                    {suggestedYear ?? "—"}
                                  </div>
                                </>
                              ) : (
                                <span className="text-slate-400">—</span>
                              )}
                            </td>
                            <td className="px-3 py-2 font-mono text-[11px]">
                              {r.chosen_id ? (
                                <a
                                  href={`https://www.imdb.com/title/${r.chosen_id}/`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 text-teal-600 hover:underline"
                                >
                                  {r.chosen_id}{" "}
                                  <ExternalLink className="h-3 w-3" />
                                </a>
                              ) : (
                                <span className="text-slate-400">—</span>
                              )}
                            </td>
                            <td className="px-3 py-2">
                              <ConfPill value={r.confidence} />
                            </td>
                            <td className="px-3 py-2">
                              <StatusBadge status={r.status} />
                            </td>
                            <td className="min-w-[190px] px-3 py-2">
                              {/* 2) alternative from candidate dropdown */}
                              {r.candidates.length > 0 && (
                                <select
                                  value={r.chosen_id || ""}
                                  onChange={(e) =>
                                    onPickCandidate(r, e.target.value)
                                  }
                                  className="mb-1.5 w-full rounded-md border border-border bg-background px-2 py-1 text-[11px] focus:outline-none focus:ring-1 focus:ring-teal-500/50"
                                >
                                  <option value="">Choose candidate…</option>
                                  {r.candidates.map((c) => (
                                    <option key={c.imdb_id} value={c.imdb_id}>
                                      {c.title} ({c.year ?? "?"}) · {c.imdb_id}
                                    </option>
                                  ))}
                                </select>
                              )}
                              {/* 3) manual exact id for tough/unmatched rows */}
                              <input
                                value={manualEdits[r.id] ?? r.manual_id ?? ""}
                                onChange={(e) => onManualId(r, e.target.value)}
                                placeholder="Paste tt#######"
                                className={cn(
                                  "w-full rounded-md border bg-background px-2 py-1 font-mono text-[11px] focus:outline-none focus:ring-1 focus:ring-teal-500/50",
                                  manualEdits[r.id] &&
                                    !IMDB_ID_RE.test(manualEdits[r.id])
                                    ? "border-rose-400"
                                    : "border-border",
                                )}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <button
                    onClick={confirmAllHigh}
                    className="inline-flex items-center gap-2 rounded-lg border border-teal-200 bg-teal-50 px-3 py-2 text-sm font-semibold text-teal-700 hover:bg-teal-100 dark:border-teal-500/30 dark:bg-teal-500/10 dark:text-teal-400"
                  >
                    <CheckCircle2 className="h-4 w-4" /> Confirm All
                    High-Confidence
                  </button>
                  <button
                    onClick={importConfirmed}
                    disabled={!confirmedRows.length || importing || matching}
                    className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                  >
                    {importing ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                      <RefreshCw className="h-4 w-4" />
                    )}
                    Import {confirmedRows.length || ""} Confirmed Item(s)
                  </button>
                  <span className="text-[11px] text-slate-400">
                    Import scrapes full details + parental guide (User Story 1)
                    and upserts them.
                  </span>
                </div>
              </>
            )}
          </section>

          {/* Activity log */}
          <section className="rounded-xl border border-border bg-card p-5">
            <h3 className="mb-2 font-semibold text-foreground">Activity Log</h3>
            <div
              ref={logRef}
              className="max-h-48 space-y-1 overflow-auto font-mono text-[11px] text-slate-500 dark:text-slate-400"
            >
              {log.length === 0 && <p className="text-slate-400">—</p>}
              {log.map((l) => (
                <p key={l.id}>
                  <span className="text-slate-400">[{l.time}]</span> {l.msg}
                </p>
              ))}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
