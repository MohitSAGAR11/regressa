/** One number and its likely range on a line. Every value is written out, so nothing depends on hovering. */
import type { CSSProperties } from "react";
import { isZero, percent, signedPoints } from "../lib/format.ts";
import { scaleFor } from "../lib/scale.ts";
import type { Interval } from "../types.ts";

interface Props {
  readonly value: number;
  readonly interval: Interval;
  /** A change is drawn around zero, a share between 0% and 100%. */
  readonly kind: "change" | "share";
  /** As a fraction, for a change. */
  readonly allowedDrop?: number;
  readonly label: string;
}

/** Percent of the width the note in the shaded part needs. */
const WIDE_ENOUGH = 35;
const ENDS_APART = 18;
const TOO_CLOSE = 5;

const at = (position: number): CSSProperties => ({ left: `${position.toFixed(2)}%` });

export function RangeChart({ value, interval, kind, allowedDrop = 0, label }: Props) {
  const scale = scaleFor(kind, [interval.low, interval.high, value, -allowedDrop]);
  const write = kind === "change" ? signedPoints : percent;
  const [low, high] = [scale.place(interval.low), scale.place(interval.high)];
  const limit = scale.place(-allowedDrop);
  const middle = scale.place(value);
  // An end's label is left out where it would cover the value's or say what the axis already says.
  const ends = [interval.low, interval.high].filter(
    (end) => high - low >= ENDS_APART && Math.abs(scale.place(end) - middle) > TOO_CLOSE && !(kind === "change" && isZero(end)),
  );
  return (
    <figure className="range">
      <figcaption className="hidden">{label}</figcaption>
      <div className="range-plot" aria-hidden="true">
        {kind === "change" && (
          <>
            <div className="range-fail" style={{ width: `${limit.toFixed(2)}%` }}>
              {limit > WIDE_ENOUGH && <span>FAIL when all of the bar is in here</span>}
            </div>
            <div className="range-line range-zero" style={at(scale.place(0))}>
              <span>No change</span>
            </div>
            {allowedDrop > 0 && (
              <div className={`range-line range-limit${limit < WIDE_ENOUGH ? " range-limit-left" : ""}`} style={at(limit)}>
                <span>Allowed drop</span>
              </div>
            )}
          </>
        )}
        <div className="range-bar" style={{ left: `${low.toFixed(2)}%`, width: `${(high - low).toFixed(2)}%` }} />
        <div className="range-dot" style={at(middle)}>
          <span>{write(value)}</span>
        </div>
        {ends.map((end) => (
          <span key={end} className="range-end" style={at(scale.place(end))}>
            {write(end)}
          </span>
        ))}
      </div>
      <div className="range-axis" aria-hidden="true">
        {scale.ticks.map((tick) => (
          <span key={tick} style={at(scale.place(tick))}>
            {write(tick)}
          </span>
        ))}
      </div>
    </figure>
  );
}
