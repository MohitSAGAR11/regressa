/** Small signs for results. Each has its own shape, so none depends on colour. */
import type { ReactNode } from "react";
import { plural } from "../lib/format.ts";
import { type Mark, markOf } from "../lib/model.ts";
import type { Tone } from "../lib/words.ts";
import type { Status } from "../lib/cases.ts";
import type { Trial } from "../types.ts";

const SHAPES = {
  tick: <path d="M2.5 6.5 5 9l4.5-6" />,
  cross: <path d="m3 3 6 6m0-6L3 9" />,
  gap: <circle cx="6" cy="6" r="3.6" strokeDasharray="2 1.8" />,
  down: <path d="M6 2v7.5M2.8 6.4 6 9.8l3.2-3.4" />,
  up: <path d="M6 10V2.5M2.8 5.6 6 2.2l3.2 3.4" />,
  level: <path d="M2.5 6h7" />,
  unsure: <path d="M3.9 4.2a2.1 2.1 0 1 1 3.2 1.9c-.8.5-1.1.8-1.1 1.6M6 9.9v.1" />,
} as const;

export type Shape = keyof typeof SHAPES;

export function Sign({ shape, tone }: { readonly shape: Shape; readonly tone: Tone | "muted" }) {
  return (
    <svg className={`sign tone-${tone}`} viewBox="0 0 12 12" aria-hidden="true">
      {SHAPES[shape]}
    </svg>
  );
}

const MARKS: Record<Mark, readonly [Shape, Tone | "muted", string]> = {
  passed: ["tick", "good", "passed"],
  failed: ["cross", "bad", "failed"],
  errored: ["gap", "muted", "could not be used"],
};

export const markWords = (mark: Mark): string => MARKS[mark][2];

export function MarkSign({ mark }: { readonly mark: Mark }) {
  const [shape, tone] = MARKS[mark];
  return <Sign shape={shape} tone={tone} />;
}

const MOST_SIGNS = 10;

/** One sign per run and the count in numbers. Unusable runs are named, because the count leaves them out. */
export function RunMarks({ trials }: { readonly trials: readonly Trial[] }) {
  const marks = trials.map(markOf);
  const usable = marks.filter((mark) => mark !== "errored").length;
  const passed = marks.filter((mark) => mark === "passed").length;
  const unusable = marks.length - usable;
  return (
    <span className="run-marks">
      <span className="run-count">
        {passed}
        <span className="muted"> of {usable}</span>
      </span>
      {marks.length <= MOST_SIGNS && (
        <span className="run-signs" aria-hidden="true">
          {marks.map((mark, index) => (
            <MarkSign key={trials[index]?.key.trial ?? index} mark={mark} />
          ))}
        </span>
      )}
      {unusable > 0 && <span className="hidden">, {plural(unusable, "run")} could not be used</span>}
    </span>
  );
}

const STATUS_SIGNS: Record<Status, readonly [Shape, Tone | "muted"]> = {
  lost: ["down", "bad"],
  gained: ["up", "good"],
  same: ["level", "muted"],
  unknown: ["unsure", "warn"],
  failing: ["cross", "bad"],
  passing: ["tick", "good"],
};

export function StatusSign({ status, children }: { readonly status: Status; readonly children: ReactNode }) {
  const [shape, tone] = STATUS_SIGNS[status];
  return (
    <span className="status">
      <Sign shape={shape} tone={tone} />
      {children}
    </span>
  );
}
