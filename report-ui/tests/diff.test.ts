import { describe, expect, test } from "vitest";
import { type DiffRow, diffLines } from "../src/lib/diff.ts";
import { foldEqual } from "../src/lib/folds.ts";

const joined = (row: DiffRow, side: "old" | "new"): string | null =>
  row.kind === "same" ? row.text : (row[side]?.map((part) => part.text).join("") ?? null);

const rebuilt = (rows: readonly DiffRow[], side: "old" | "new"): string =>
  rows.flatMap((row) => joined(row, side) ?? []).join("\n");

const changed = (row: DiffRow | undefined, side: "old" | "new"): readonly string[] =>
  row?.kind === "changed" ? (row[side] ?? []).filter((part) => part.changed).map((part) => part.text) : [];

describe("diffLines", () => {
  test("marks only the words that changed", () => {
    const [row] = diffLines("Returns within 30 days of delivery", "Returns within 7 days of delivery");
    expect(changed(row, "old")).toEqual(["30"]);
    expect(changed(row, "new")).toEqual(["7"]);
  });

  test("does not mark single words when the lines have little in common", () => {
    const [row] = diffLines("No, returning it from Nepal is free.", "I could not find that. Ask our team by email.");
    expect(row?.kind).toBe("changed");
    expect([...changed(row, "old"), ...changed(row, "new")]).toEqual([]);
  });

  test("leaves the other side empty for added and removed lines", () => {
    expect(diffLines("a\nb", "a\nx\nb")).toEqual([
      { kind: "same", text: "a" },
      { kind: "changed", old: null, new: [{ text: "x", changed: false }] },
      { kind: "same", text: "b" },
    ]);
  });

  test("finds changed words in text without spaces", () => {
    const [row] = diffLines("返品は30日以内です", "返品は7日以内です");
    expect(changed(row, "old").join("")).toBe("30");
  });

  test.each([
    ["", ""],
    ["", "a"],
    ["a\nb\nc", "c\nb\na"],
    ["x\n\n\ny", "x\ny\n"],
    ["1\n2\n3\n4", "0\n2\n4\n5"],
  ])("always gives back both texts: %j and %j", (before, after) => {
    const rows = diffLines(before, after);
    expect([rebuilt(rows, "old"), rebuilt(rows, "new")]).toEqual([before, after]);
  });

  test("stays quick on long texts that share nothing", () => {
    const text = (word: string) => Array.from({ length: 5000 }, (_, line) => `${word} ${line}`).join("\n");
    const start = performance.now();
    expect(diffLines(text("old"), text("new"))).toHaveLength(5000);
    expect(performance.now() - start).toBeLessThan(4000);
  });
});

describe("foldEqual", () => {
  const same = (count: number): DiffRow[] => Array.from({ length: count }, (_, i) => ({ kind: "same", text: `${i}` }));
  const change: DiffRow = { kind: "changed", old: null, new: [{ text: "x", changed: false }] };

  test("keeps three equal lines around a change and folds the rest", () => {
    const blocks = foldEqual([...same(20), change, ...same(20)]);
    expect(blocks.map((block) => [block.kind, block.rows.length])).toEqual([
      ["fold", 17],
      ["rows", 3],
      ["rows", 1],
      ["rows", 3],
      ["fold", 17],
    ]);
  });

  test("shows short stretches in full, and never loses a row", () => {
    const rows = [change, ...same(12), change];
    expect(foldEqual(rows).every((block) => block.kind === "rows")).toBe(true);
    expect(foldEqual(rows).flatMap((block) => block.rows)).toEqual(rows);
  });
});
