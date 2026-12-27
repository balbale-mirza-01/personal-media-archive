import { useEffect } from "react";
import { useLocation } from "react-router-dom";

// Which page each browser history entry showed, so that a "Back" button can
// name the page it returns to. Kept for this tab, to survive a refresh.
const KEY = "nav-trail";
const PAGES = [
  ["/movies", "Movies"],
  ["/series", "Series"],
  ["/catalog", "Catalog"],
  ["/watchlist", "Watchlist"],
  ["/genre/", "genre"],
  ["/person/", "person"],
  ["/hard-drive/", "drive"],
  ["/library", "Library"],
  ["/settings", "Settings"],
];

const read = () => {
  try {
    return JSON.parse(sessionStorage.getItem(KEY)) || {};
  } catch {
    return {};
  }
};

export function NavTrail() {
  const { pathname } = useLocation();
  useEffect(() => {
    try {
      const trail = read();
      trail[window.history.state?.idx ?? 0] = pathname;
      sessionStorage.setItem(KEY, JSON.stringify(trail));
    } catch {
      // No storage: the button falls back to the list of the title's type.
    }
  }, [pathname]);
  return null;
}

/** The page behind this one in the app's history, or null. */
export function previousPage() {
  const index = window.history.state?.idx ?? 0;
  const path = index > 0 ? read()[index - 1] : null;
  if (!path || path === "/login") return null;
  if (path === "/") return { path, name: "Dashboard" };
  const known = PAGES.find(([prefix]) => path.startsWith(prefix));
  return { path, name: known ? known[1] : "previous page" };
}
