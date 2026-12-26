/** Text an app or model wrote. It is untrusted: always plain text, never markup or links. */
import { useMemo, useState } from "react";
import { type DiffRow, diffLines, type Part } from "../lib/diff.ts";
import { type Block, foldEqual } from "../lib/folds.ts";
import { asText, plural, visible } from "../lib/format.ts";
import type { Json } from "../types.ts";

const LONG_LINES = 24;
const LONG_TEXT = 2400;

const isLong = (text: string): boolean => text.length > LONG_TEXT || text.split("\n").length > LONG_LINES;

/** Long texts scroll in their own box, which then has to be reachable by keyboard. */
const scrollBox = (long: boolean, label: string) =>
  long ? { className: "output output-long", tabIndex: 0, role: "region", "aria-label": label } : { className: "output" };

const scrollToEnd = (box: HTMLElement | null) => box?.scrollTo(0, box.scrollHeight);

interface OutputProps {
  readonly value: Json;
  readonly label: string;
  /** Start at the last lines, where an error says what went wrong. */
  readonly fromEnd?: boolean;
}

export function Output({ value, label, fromEnd = false }: OutputProps) {
  const text = visible(asText(value));
  if (text === "") return <p className="empty">Empty text</p>;
  return (
    <pre {...scrollBox(isLong(text), label)} dir="auto" ref={fromEnd ? scrollToEnd : null}>
      {text}
    </pre>
  );
}

function Line({ parts, side }: { readonly parts: readonly Part[] | null; readonly side: "old" | "new" }) {
  if (parts === null) return <div className={`line line-${side} line-none`} />;
  const Tag = side === "old" ? "del" : "ins";
  return (
    <Tag className={`line line-${side}`} dir="auto">
      {parts.map((part, index) => (part.changed ? <mark key={index}>{part.text}</mark> : part.text))}
      {"\n"}
    </Tag>
  );
}

function Row({ row }: { readonly row: DiffRow }) {
  if (row.kind === "same") {
    return (
      <div className="diff-row diff-same">
        <div className="line" dir="auto">{row.text || "\u200b"}</div>
        <div className="line line-copy" dir="auto" aria-hidden="true">{row.text || "\u200b"}</div>
      </div>
    );
  }
  return (
    <div className="diff-row">
      <Line parts={row.old} side="old" />
      <Line parts={row.new} side="new" />
    </div>
  );
}

function Rows({ block }: { readonly block: Block }) {
  const [open, setOpen] = useState(false);
  if (block.kind === "fold" && !open) {
    return (
      <button type="button" className="fold" onClick={() => setOpen(true)}>
        Show {plural(block.rows.length, "line")} that did not change
      </button>
    );
  }
  return block.rows.map((row, index) => <Row key={block.from + index} row={row} />);
}

/** Old on the left and new on the right, or one above the other on a narrow screen. */
export function OutputDiff({ old, next, label }: { readonly old: Json; readonly next: Json; readonly label: string }) {
  const [before, after] = [visible(asText(old)), visible(asText(next))];
  const blocks = useMemo(() => foldEqual(diffLines(before, after)), [before, after]);
  return (
    <div {...scrollBox(isLong(before) || isLong(after), label)}>
      <div className="diff">
        {blocks.map((block) => (
          <Rows key={block.from} block={block} />
        ))}
      </div>
    </div>
  );
}
