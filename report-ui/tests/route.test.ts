import { expect, test } from "vitest";
import { NO_FILTERS } from "../src/lib/cases.ts";
import { ABOUT_LINK, caseLink, overviewLink, parseRoute } from "../src/lib/route.ts";

test("every link leads back to the view it was made for", () => {
  const filters = { status: "lost", tag: "a & b?#", step: "re/rank", text: "30 días" } as const;
  expect(parseRoute(overviewLink(filters))).toEqual({ view: "overview", filters });
  expect(parseRoute(caseLink("a.b_c-1", 0, 2))).toEqual({ view: "case", id: "a.b_c-1", old: 0, new: 2 });
  expect(parseRoute(ABOUT_LINK)).toEqual({ view: "about" });
});

test("runs are numbered from 1 in the address", () => {
  expect(caseLink("x", 0, null)).toBe("#/case/x?old=1");
});

test.each(["", "#", "#/", "#/nothing-here", "#/case", "#/?status=%3Cb%3E"])("%j shows the overview", (hash) => {
  expect(parseRoute(hash)).toEqual({ view: "overview", filters: NO_FILTERS });
});

test("bad run numbers and broken escapes are ignored", () => {
  expect(parseRoute("#/case/%E0%A4%A?old=0&new=abc")).toEqual({ view: "case", id: "%E0%A4%A", old: null, new: null });
});
