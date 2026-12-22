// Lightweight backend health check used by the Login page and Layout banner.
// The store runs in "api" mode when it can read the backend. Otherwise it shows
// the read-only offline copy kept in IndexedDB.

import { API_BASE } from "@/api/client";

export async function pingBackend(timeoutMs = 2500) {
  try {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), timeoutMs);
    const res = await fetch(`${API_BASE}/health/`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: ctrl.signal,
    });
    clearTimeout(t);
    return res.ok;
  } catch {
    return false;
  }
}
