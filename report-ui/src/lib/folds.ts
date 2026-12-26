/** Long stretches of equal lines are folded away, so a change deep in a long text is easy to find. */
import type { DiffRow } from "./diff.ts";

export type Block =
  | { readonly kind: "rows"; readonly from: number; readonly rows: readonly DiffRow[] }
  | { readonly kind: "fold"; readonly from: number; readonly rows: readonly DiffRow[] };

const CONTEXT = 3;
const WORTH_FOLDING = 10;

/** Splits rows into shown and folded blocks. `from` is a block's first row, and identifies it. */
export function foldEqual(rows: readonly DiffRow[]): readonly Block[] {
  const blocks: Block[] = [];
  let index = 0;
  while (index < rows.length) {
    const same = rows[index]?.kind === "same";
    const next = rows.findIndex((row, at) => at > index && (row.kind === "same") !== same);
    const end = next === -1 ? rows.length : next;
    const before = index === 0 ? 0 : CONTEXT;
    const after = end === rows.length ? 0 : CONTEXT;
    if (same && end - index - before - after >= WORTH_FOLDING) {
      blocks.push(
        { kind: "rows", from: index, rows: rows.slice(index, index + before) },
        { kind: "fold", from: index + before, rows: rows.slice(index + before, end - after) },
        { kind: "rows", from: end - after, rows: rows.slice(end - after, end) },
      );
    } else {
      blocks.push({ kind: "rows", from: index, rows: rows.slice(index, end) });
    }
    index = end;
  }
  return blocks.filter((block) => block.rows.length > 0);
}
