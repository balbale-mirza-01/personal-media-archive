// Fetching IMDb details for titles that are already in the catalog.
import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { CloudDownload, Loader2 } from "lucide-react";
import { scanApi } from "@/api/endpoints";
import { useStore } from "@/lib/StoreContext";
import { useReadOnly } from "@/lib/useReadOnly";
import { ImdbCredentialsPanel } from "@/components/ImdbCredentialsPanel";
import { TitleLink } from "@/components/TitleLink";
import { Modal, Field } from "@/pages/Genres";

const PAUSE_MS = 1000; // between titles, to be gentle with IMDb

export const hasImdbId = (media) => /^tt\d+$/.test(media.imdb_id);

// {ok, blocked, text, existingId} for one request.
function outcome(res) {
  if (res.error)
    return {
      ok: false,
      blocked: res.blocked,
      text: res.blocked
        ? "IMDb blocked the request. Add a fresh token under IMDb connection, then try again."
        : res.error,
      existingId: res.existing_id,
    };
  return {
    ok: true,
    blocked: res.blocked,
    text: res.incomplete || "Details saved.",
  };
}

/** "Fetch details" / "Refresh details" for one title. */
export function FetchDetailsButton({ media }) {
  const { fetchDetails, refresh } = useStore();
  const { ro } = useReadOnly();
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [result, setResult] = useState(null);

  // Another title, another story.
  useEffect(() => setResult(null), [media.id]);

  const run = async (imdbId) => {
    setChoosing(false);
    setBusy(true);
    setResult(null);
    try {
      const res = await fetchDetails(media.id, imdbId);
      setResult(outcome(res));
      if (!res.error) refresh();
    } catch (err) {
      setResult({ ok: false, text: err.message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button
        onClick={() => (hasImdbId(media) ? run() : setChoosing(true))}
        className="inline-flex items-center gap-1.5 text-sm text-slate-400 hover:text-teal-500 transition-colors disabled:opacity-60"
        {...ro}
        disabled={busy || ro.disabled}
      >
        {busy ? (
          <Loader2 className="h-4 w-4 animate-spin" />
        ) : (
          <CloudDownload className="h-4 w-4" />
        )}
        {busy
          ? "Fetching…"
          : media.details_fetched_at
            ? "Refresh details"
            : "Fetch details"}
      </button>
      {choosing && (
        <ChooseTitleModal
          media={media}
          onChoose={run}
          onClose={() => setChoosing(false)}
        />
      )}
      {result && (
        <Modal title="IMDb details" onClose={() => setResult(null)}>
          <p
            role="status"
            className={
              result.ok
                ? "text-sm text-foreground"
                : "text-sm text-rose-600 dark:text-rose-400"
            }
          >
            {result.text}
          </p>
          {result.existingId && (
            <p className="mt-2 text-sm">
              <Link
                to={`/media/${result.existingId}`}
                onClick={() => setResult(null)}
                className="text-teal-600 hover:underline"
              >
                Open the title that has this id
              </Link>
            </p>
          )}
          {result.blocked && (
            <div className="mt-3">
              <ImdbCredentialsPanel />
            </div>
          )}
        </Modal>
      )}
    </>
  );
}

// A title without an IMDb id: pick the right one first.
function ChooseTitleModal({ media, onChoose, onClose }) {
  const [candidates, setCandidates] = useState(null); // null while searching
  const [error, setError] = useState("");
  const [picked, setPicked] = useState("");
  const [typed, setTyped] = useState("");
  const query = media.release_year
    ? `${media.title_english} (${media.release_year})`
    : media.title_english;

  useEffect(() => {
    let cancelled = false;
    scanApi
      .bulkMatch([query], 0)
      .then((data) => {
        if (cancelled) return;
        setCandidates(data.rows?.[0]?.candidates || []);
        if (data.summary?.blocked)
          setError("IMDb blocked the search. You can still type the id.");
      })
      .catch((err) => {
        if (cancelled) return;
        setCandidates([]);
        setError(err.message);
      });
    return () => {
      cancelled = true;
    };
  }, [query]);

  const chosen = typed.trim() || picked;

  return (
    <Modal title="Which title is this?" onClose={onClose}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onChoose(chosen);
        }}
        className="space-y-4"
      >
        <p className="text-sm text-slate-500 dark:text-slate-400">
          &quot;{query}&quot; has no IMDb id yet. IMDb&apos;s title, year and
          synopsis will replace yours; your rating, notes, tags and watch status
          stay.
        </p>
        {candidates === null ? (
          <p className="flex items-center gap-2 text-sm text-slate-500">
            <Loader2 className="h-4 w-4 animate-spin" /> Searching IMDb…
          </p>
        ) : candidates.length === 0 ? (
          <p className="text-sm text-slate-500">No match found.</p>
        ) : (
          <div className="max-h-56 overflow-y-auto scrollbar-thin space-y-1">
            {candidates.map((c) => (
              <label
                key={c.imdb_id}
                className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm cursor-pointer"
              >
                <input
                  type="radio"
                  name="candidate"
                  checked={!typed.trim() && picked === c.imdb_id}
                  onChange={() => {
                    setPicked(c.imdb_id);
                    setTyped("");
                  }}
                />
                <span className="min-w-0 flex-1 text-foreground">
                  {c.title} {c.year ? `(${c.year})` : ""}
                  · {c.media_type === "series" ? "series" : "film"}
                </span>
                <a
                  href={`https://www.imdb.com/title/${c.imdb_id}/`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-mono text-xs text-teal-600 hover:underline"
                >
                  {c.imdb_id}
                </a>
              </label>
            ))}
          </div>
        )}
        {error && (
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
        )}
        <Field label="Or type an IMDb id or address">
          <input
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            placeholder="tt#######"
            className="input font-mono"
          />
        </Field>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={!chosen}
            className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
          >
            Fetch details
          </button>
        </div>
      </form>
    </Modal>
  );
}

/** Several titles, one at a time, with a log and a Stop button. */
export function BulkFetchModal({ ids, onClose }) {
  const { db, fetchDetails, refresh } = useStore();
  // Fixed when the window opens; fetching changes db.media.
  const [titles] = useState(() =>
    ids.map((id) => db.media.find((m) => m.id === id)).filter(Boolean),
  );
  const ready = titles.filter(hasImdbId);
  const without = titles.filter((m) => !hasImdbId(m));
  const [log, setLog] = useState([]);
  const [state, setState] = useState("idle"); // idle, running, stopping, done
  const [blocked, setBlocked] = useState(false);
  const stop = useRef(false);
  const fetched = useRef(false);
  const end = useRef(null);

  useEffect(() => {
    stop.current = false;
    return () => {
      stop.current = true; // leaving the page stops the run
    };
  }, []);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [log]);

  const say = (text, ok = true) => setLog((l) => [...l, { text, ok }]);

  const run = async () => {
    stop.current = false;
    setState("running");
    setBlocked(false);
    setLog([]);
    let done = 0;
    let refused = false;
    for (let i = 0; i < ready.length && !stop.current; i++) {
      const m = ready[i];
      const at = `${i + 1}/${ready.length} ${m.title_english}`;
      let result;
      try {
        result = outcome(await fetchDetails(m.id));
      } catch (err) {
        result = { ok: false, text: err.message };
      }
      say(`${at}: ${result.text}`, result.ok);
      if (result.ok) {
        done++;
        fetched.current = true;
      }
      if (result.blocked) {
        refused = true;
        setBlocked(true);
        break;
      }
      if (i < ready.length - 1 && !stop.current)
        await new Promise((wake) => setTimeout(wake, PAUSE_MS));
    }
    say(
      `${stop.current || refused ? "Stopped" : "Finished"}: ${done} of ${ready.length} fetched.`,
    );
    setState("done");
    if (fetched.current) refresh();
  };

  const running = state === "running" || state === "stopping";
  const close = () => {
    stop.current = true;
    onClose();
  };

  return (
    <Modal title="Fetch details" onClose={running ? () => {} : close}>
      <div className="space-y-4">
        <p className="text-sm text-slate-500 dark:text-slate-400">
          {ready.length} title(s) with an IMDb id will be fetched one at a time.
          IMDb values replace title, year and synopsis; your rating, notes, tags
          and watch status stay.
        </p>
        {without.length > 0 && (
          <div className="text-sm">
            <p className="text-amber-600 dark:text-amber-400">
              No IMDb id, so open each and press Fetch details there:
            </p>
            <ul className="mt-1 max-h-28 overflow-y-auto scrollbar-thin">
              {without.map((m) => (
                <li key={m.id}>
                  <TitleLink id={m.id} title={m.title_english} />
                </li>
              ))}
            </ul>
          </div>
        )}
        {log.length > 0 && (
          <div
            role="log"
            className="max-h-48 overflow-y-auto scrollbar-thin rounded-lg border border-border p-2 text-xs space-y-1"
          >
            {log.map((l, i) => (
              <p
                key={i}
                className={l.ok ? "text-foreground" : "text-rose-600"}
              >
                {l.text}
              </p>
            ))}
            <div ref={end} />
          </div>
        )}
        {blocked && <ImdbCredentialsPanel />}
        <div className="flex justify-end gap-2">
          {running ? (
            <button
              onClick={() => {
                stop.current = true;
                setState("stopping");
              }}
              disabled={state === "stopping"}
              className="rounded-lg border border-rose-300 px-4 py-2 text-sm text-rose-600 disabled:opacity-50"
            >
              {state === "stopping" ? "Stopping…" : "Stop"}
            </button>
          ) : (
            <>
              <button
                onClick={close}
                className="rounded-lg border border-border px-4 py-2 text-sm text-slate-600 dark:text-slate-300"
              >
                Close
              </button>
              <button
                onClick={run}
                disabled={!ready.length}
                className="rounded-lg bg-teal-600 hover:bg-teal-700 disabled:opacity-50 text-white px-4 py-2 text-sm font-medium"
              >
                {state === "done" ? "Run again" : "Start"}
              </button>
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
