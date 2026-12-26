import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { parseRoute, type Route } from "./route.ts";

const visitOf = (state: unknown): number | null =>
  typeof state === "object" && state !== null && "visit" in state && typeof state.visit === "number"
    ? state.visit
    : null;

/** Replaces the address without a new entry in the history, for typing in a filter. */
export function replaceHash(hash: string): void {
  window.history.replaceState(window.history.state, "", hash);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/**
 * The current view. Following a link starts at the top with focus on the heading;
 * going back returns to where the page was scrolled.
 */
export function useRoute(): Route {
  const [hash, setHash] = useState(window.location.hash);
  const scrolls = useRef(new Map<number, number>());
  const visit = useRef<number | null>(null);

  useEffect(() => {
    window.history.scrollRestoration = "manual";
    const onScroll = () => void scrolls.current.set(visit.current ?? 0, window.scrollY);
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("hashchange", onHash);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("hashchange", onHash);
    };
  }, []);

  useLayoutEffect(() => {
    const known = visitOf(window.history.state);
    if (visit.current === null) {
      // The page was just opened or reloaded: leave focus and scroll alone.
      visit.current = known ?? 0;
      window.history.replaceState({ visit: visit.current }, "");
      return;
    }
    if (known === visit.current) return;
    if (known !== null) {
      visit.current = known;
      window.scrollTo(0, scrolls.current.get(known) ?? 0);
      return;
    }
    const next = Math.max(visit.current, ...scrolls.current.keys()) + 1;
    visit.current = next;
    scrolls.current.set(next, 0);
    window.history.replaceState({ visit: next }, "");
    window.scrollTo(0, 0);
    document.querySelector<HTMLElement>("h1")?.focus({ preventScroll: true });
  }, [hash]);

  return useMemo(() => parseRoute(hash), [hash]);
}
