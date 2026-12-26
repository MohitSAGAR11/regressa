/** Line-by-line difference between two texts, with the changed words marked inside changed lines. */

export interface Part {
  readonly text: string;
  readonly changed: boolean;
}

export type DiffRow =
  | { readonly kind: "same"; readonly text: string }
  | { readonly kind: "changed"; readonly old: readonly Part[] | null; readonly new: readonly Part[] | null };

type Edit = { readonly kind: "same" | "old" | "new"; readonly text: string };

/** Above this, comparing takes too long, and everything between the shared ends is shown as changed. */
const MAX_CELLS = 1_000_000;
/** Lines that share less than this are shown as wholly different; marking single words would be noise. */
const MIN_SHARED = 0.35;

const edits = (kind: Edit["kind"], texts: readonly string[]): readonly Edit[] => texts.map((text) => ({ kind, text }));

/** Longest common subsequence, as a table of lengths for every pair of suffixes. */
function lengths(a: readonly string[], b: readonly string[]): (i: number, j: number) => number {
  const width = b.length + 1;
  const table = new Uint32Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[i * width + j] =
        a[i] === b[j]
          ? (table[(i + 1) * width + j + 1] ?? 0) + 1
          : Math.max(table[(i + 1) * width + j] ?? 0, table[i * width + j + 1] ?? 0);
    }
  }
  return (i, j) => table[i * width + j] ?? 0;
}

function compareMiddle(a: readonly string[], b: readonly string[]): readonly Edit[] {
  if (a.length * b.length > MAX_CELLS) return [...edits("old", a), ...edits("new", b)];
  const shared = lengths(a, b);
  const result: Edit[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    const [left, right] = [a[i] ?? "", b[j] ?? ""];
    if (left === right) {
      result.push({ kind: "same", text: left });
      i += 1;
      j += 1;
    } else if (shared(i + 1, j) >= shared(i, j + 1)) {
      result.push({ kind: "old", text: left });
      i += 1;
    } else {
      result.push({ kind: "new", text: right });
      j += 1;
    }
  }
  return [...result, ...edits("old", a.slice(i)), ...edits("new", b.slice(j))];
}

function compare(a: readonly string[], b: readonly string[]): readonly Edit[] {
  const shortest = Math.min(a.length, b.length);
  let start = 0;
  while (start < shortest && a[start] === b[start]) start += 1;
  let end = 0;
  while (end < shortest - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end += 1;
  return [
    ...edits("same", a.slice(0, start)),
    ...compareMiddle(a.slice(start, a.length - end), b.slice(start, b.length - end)),
    ...edits("same", a.slice(a.length - end)),
  ];
}

const segmenter = new Intl.Segmenter(undefined, { granularity: "word" });
const words = (line: string): readonly string[] => Array.from(segmenter.segment(line), (part) => part.segment);

const side = (all: readonly Edit[], kind: "old" | "new"): readonly Part[] =>
  all
    .filter((edit) => edit.kind === kind || edit.kind === "same")
    .reduce<readonly Part[]>((parts, edit) => {
      const changed = edit.kind !== "same";
      const last = parts.at(-1);
      return last?.changed === changed
        ? [...parts.slice(0, -1), { text: last.text + edit.text, changed }]
        : [...parts, { text: edit.text, changed }];
    }, []);

const plain = (text: string): readonly Part[] => [{ text, changed: false }];

function pairLines(before: string, after: string): DiffRow {
  const all = compare(words(before), words(after));
  const kept = all.filter((edit) => edit.kind === "same" && edit.text.trim() !== "");
  const share = (2 * kept.reduce((sum, edit) => sum + edit.text.length, 0)) / Math.max(1, before.length + after.length);
  if (share < MIN_SHARED) return { kind: "changed", old: plain(before), new: plain(after) };
  return { kind: "changed", old: side(all, "old"), new: side(all, "new") };
}

/** Removed and added lines next to each other are put side by side. */
function pairBlock(block: readonly Edit[]): readonly DiffRow[] {
  const before = block.filter((edit) => edit.kind === "old");
  const after = block.filter((edit) => edit.kind === "new");
  return Array.from({ length: Math.max(before.length, after.length) }, (_, index): DiffRow => {
    const [left, right] = [before[index], after[index]];
    if (left && right) return pairLines(left.text, right.text);
    return { kind: "changed", old: left ? plain(left.text) : null, new: right ? plain(right.text) : null };
  });
}

export function diffLines(before: string, after: string): readonly DiffRow[] {
  const rows: DiffRow[] = [];
  let block: Edit[] = [];
  for (const edit of compare(before.split("\n"), after.split("\n"))) {
    if (edit.kind === "same") {
      rows.push(...pairBlock(block), { kind: "same", text: edit.text });
      block = [];
    } else {
      block.push(edit);
    }
  }
  return [...rows, ...pairBlock(block)];
}
