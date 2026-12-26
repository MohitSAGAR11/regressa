/** A straight axis with round tick values. */

export interface Scale {
  /** Where a value goes, in percent of the width. */
  readonly place: (value: number) => number;
  readonly ticks: readonly number[];
}

const STEPS = [0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5];
const MOST_TICKS = 6;
const EDGE = 0.06;

export function scaleFor(kind: "change" | "share", values: readonly number[]): Scale {
  const [low, high] = kind === "share" ? [0, 1] : [Math.min(0, ...values), Math.max(0, ...values)];
  const pad = kind === "share" ? 0 : Math.max((high - low) * EDGE, 0.01);
  const [start, end] = [low - pad, high + pad];
  const step = STEPS.find((size) => (end - start) / size <= MOST_TICKS) ?? 0.5;
  const first = Math.ceil(start / step - 1e-9);
  const last = Math.floor(end / step + 1e-9);
  // Counting in whole steps keeps ticks exact, where adding 0.1 again and again does not.
  const ticks = Array.from({ length: last - first + 1 }, (_, index) => Number(((first + index) * step).toFixed(4)));
  return { place: (value) => ((value - start) / (end - start)) * 100, ticks };
}
