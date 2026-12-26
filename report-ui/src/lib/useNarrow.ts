import { useSyncExternalStore } from "react";

const query = window.matchMedia("(max-width: 45rem)");

function subscribe(changed: () => void): () => void {
  query.addEventListener("change", changed);
  return () => query.removeEventListener("change", changed);
}

/** True at the width where the style sheets switch to one column. */
export const useNarrow = (): boolean => useSyncExternalStore(subscribe, () => query.matches);
