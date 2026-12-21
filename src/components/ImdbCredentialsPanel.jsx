import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, AlertTriangle, Loader2, KeyRound } from "lucide-react";
import { imdbApi } from "@/api/endpoints";
import { useStore } from "@/lib/StoreContext";
import { cn } from "@/lib/utils";

const SOURCE_TEXT = {
  manual: "Saved in the app",
  env: "From the server environment",
  default: "Nothing saved (default User-Agent, no token)",
};

// Plain words for the error codes the backend sends.
function describeError(err) {
  const code = err?.payload?.code;
  if (code === "imdb_blocked")
    return "IMDb blocked the request. The token is missing, expired or does not match the User-Agent. Copy a fresh one from your browser.";
  if (code === "imdb_not_found") return "IMDb has no such title.";
  return err?.message || "Request failed.";
}

/**
 * The aws-waf-token and User-Agent IMDb scraping needs.
 * The token is sent to the backend and never shown again: the backend only
 * says whether one is stored and how long it is.
 */
export function ImdbCredentialsPanel({ onStatus }) {
  const { mode } = useStore();
  const [status, setStatus] = useState(null);
  const [token, setToken] = useState("");
  const [userAgent, setUserAgent] = useState("");
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState(null); // {tone: "ok" | "err", text}

  const apply = useCallback(
    (next) => {
      setStatus(next);
      setUserAgent(next.user_agent || "");
      onStatus?.(next);
    },
    [onStatus],
  );

  useEffect(() => {
    if (mode !== "api") return;
    let cancelled = false;
    imdbApi
      .getCredentials()
      .then((data) => !cancelled && apply(data))
      .catch((err) => {
        if (!cancelled) setMessage({ tone: "err", text: describeError(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [mode, apply]);

  const run = async (name, work) => {
    setBusy(name);
    setMessage(null);
    try {
      await work();
    } catch (err) {
      setMessage({ tone: "err", text: describeError(err) });
    } finally {
      setBusy("");
    }
  };

  const save = () =>
    run("save", async () => {
      const payload = {};
      if (token.trim()) payload.aws_waf_token = token.trim();
      if (userAgent.trim() && userAgent.trim() !== status?.user_agent)
        payload.user_agent = userAgent.trim();
      if (!Object.keys(payload).length) {
        setMessage({ tone: "err", text: "Nothing new to save." });
        return;
      }
      apply(await imdbApi.setCredentials(payload));
      setToken("");
      setMessage({
        tone: "ok",
        text: "Saved. Use Test connection to check it.",
      });
    });

  const clear = () => {
    if (!window.confirm("Remove the saved token and User-Agent?")) return;
    run("clear", async () => {
      apply(await imdbApi.clearCredentials());
      setToken("");
      setMessage({ tone: "ok", text: "Cleared." });
    });
  };

  const test = () =>
    run("test", async () => {
      const data = await imdbApi.test();
      setMessage({
        tone: "ok",
        text: `Connection works (read "${data.title}" from IMDb).`,
      });
    });

  if (mode !== "api") {
    return (
      <p className="text-sm text-slate-500 dark:text-slate-400">
        The IMDb connection is stored by the backend. Connect to the backend
        first.
      </p>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-medium",
            status?.has_token
              ? "bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-400"
              : "bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-400",
          )}
        >
          <KeyRound className="h-3.5 w-3.5" />
          {status
            ? status.has_token
              ? `Token stored (${status.token_length} characters)`
              : "No token"
            : "Loading…"}
        </span>
        {status && (
          <span className="text-slate-500 dark:text-slate-400">
            {SOURCE_TEXT[status.source] || status.source}
          </span>
        )}
      </div>

      <label className="block">
        <span className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
          aws-waf-token
        </span>
        <input
          type="password"
          value={token}
          onChange={(e) => setToken(e.target.value)}
          autoComplete="off"
          spellCheck={false}
          placeholder={
            status?.has_token
              ? "Paste a new token to replace the stored one"
              : "Paste the cookie value"
          }
          className="input"
        />
      </label>

      <label className="block">
        <span className="mb-1 flex items-center justify-between text-xs font-medium text-slate-500 dark:text-slate-400">
          User-Agent
          <button
            type="button"
            onClick={() => setUserAgent(navigator.userAgent)}
            className="text-teal-600 hover:underline dark:text-teal-400"
          >
            Use this browser&apos;s User-Agent
          </button>
        </span>
        <textarea
          value={userAgent}
          onChange={(e) => setUserAgent(e.target.value)}
          rows={2}
          spellCheck={false}
          className="input"
        />
      </label>

      <div className="flex flex-wrap gap-2">
        <button
          onClick={save}
          disabled={!!busy}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-700 disabled:opacity-60"
        >
          {busy === "save" && <Loader2 className="h-4 w-4 animate-spin" />}
          Save
        </button>
        <button
          onClick={test}
          disabled={!!busy}
          className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-slate-600 hover:border-teal-400 disabled:opacity-60 dark:text-slate-300"
        >
          {busy === "test" && <Loader2 className="h-4 w-4 animate-spin" />}
          Test connection
        </button>
        <button
          onClick={clear}
          disabled={!!busy || status?.source !== "manual"}
          className="inline-flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm font-medium text-rose-600 hover:border-rose-400 disabled:opacity-50 dark:text-rose-400"
        >
          Clear
        </button>
      </div>

      {message && (
        <div
          role="status"
          className={cn(
            "flex items-start gap-2 rounded-lg border px-3 py-2 text-sm",
            message.tone === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-400"
              : "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-400",
          )}
        >
          {message.tone === "ok" ? (
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          ) : (
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          )}
          {message.text}
        </div>
      )}

      <ol className="list-decimal space-y-1 pl-5 text-xs text-slate-500 dark:text-slate-400">
        <li>Open imdb.com in your browser and make sure the page loads.</li>
        <li>
          Open the developer tools (F12), then Application, then Cookies, then
          https://www.imdb.com.
        </li>
        <li>Copy the value of the cookie named aws-waf-token and paste it above.</li>
        <li>
          Use the User-Agent button above in that same browser, then Save and
          Test connection.
        </li>
      </ol>
      <p className="text-xs text-slate-400 dark:text-slate-500">
        The token is kept by the backend on this computer and is never sent back
        to the page. It expires after a while; when IMDb starts blocking
        requests, paste a fresh one.
      </p>
    </div>
  );
}
