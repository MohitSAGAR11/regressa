/** Every view has an address after the #, so it can be linked and the back button works. */
import { type Filters, NO_FILTERS, type Status } from "./cases.ts";

export type Route =
  | { readonly view: "overview"; readonly filters: Filters }
  | { readonly view: "case"; readonly id: string; readonly old: number | null; readonly new: number | null }
  | { readonly view: "about" };

const STATUSES: ReadonlySet<string> = new Set(["lost", "gained", "same", "unknown", "failing", "passing"]);
const isStatus = (value: string | null): value is Status => value !== null && STATUSES.has(value);

const trialNumber = (value: string | null): number | null =>
  value !== null && /^\d{1,4}$/.test(value) && Number(value) > 0 ? Number(value) - 1 : null;

function decode(part: string): string {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

export function parseRoute(hash: string): Route {
  const [path = "", search = ""] = hash.replace(/^#\/?/, "").split("?", 2);
  const query = new URLSearchParams(search);
  const [view, id] = path.split("/");
  if (view === "about") return { view: "about" };
  if (view === "case" && id) {
    return { view: "case", id: decode(id), old: trialNumber(query.get("old")), new: trialNumber(query.get("new")) };
  }
  const status = query.get("status");
  return {
    view: "overview",
    filters: {
      status: isStatus(status) ? status : null,
      tag: query.get("tag"),
      step: query.get("step"),
      text: query.get("text") ?? "",
    },
  };
}

const withQuery = (path: string, entries: readonly (readonly [string, string | null])[]): string => {
  const query = new URLSearchParams(entries.flatMap(([key, value]) => (value ? [[key, value]] : [])));
  return query.size > 0 ? `${path}?${query.toString()}` : path;
};

export const overviewLink = (filters: Partial<Filters> = NO_FILTERS): string =>
  withQuery("#/", [
    ["status", filters.status ?? null],
    ["tag", filters.tag ?? null],
    ["step", filters.step ?? null],
    ["text", filters.text ?? null],
  ]);

/** Trials are numbered from 1 wherever people see them. */
export const caseLink = (id: string, old: number | null = null, next: number | null = null): string =>
  withQuery(`#/case/${encodeURIComponent(id)}`, [
    ["old", old === null ? null : String(old + 1)],
    ["new", next === null ? null : String(next + 1)],
  ]);

export const ABOUT_LINK = "#/about";
