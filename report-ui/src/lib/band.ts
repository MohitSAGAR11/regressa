/** Shapes for the step band, as CSS polygons in percent so they stretch with the page. */

export interface Point {
  /** Along the band, 0 to 1. */
  readonly at: number;
  /** How thick the band is there, 0 to 1. */
  readonly level: number;
}

const CURVE_START = 0.3;
const CURVE_LENGTH = 0.3;
const CURVE_POINTS = 12;
const LINE = 0.028;

const ease = (t: number): number => t * t * (3 - 2 * t);
const clamp = (value: number): number => Math.min(1, Math.max(0, value));

/** The edge of the band through one step: level on entry, a smooth drop in the middle, level on exit. */
export function edge(from: number, to: number): readonly Point[] {
  const curve = Array.from({ length: CURVE_POINTS + 1 }, (_, index) => {
    const t = index / CURVE_POINTS;
    return { at: CURVE_START + CURVE_LENGTH * t, level: from + (to - from) * ease(t) };
  });
  return [{ at: 0, level: from }, ...curve, { at: 1, level: to }];
}

const corner = ({ at, level }: Point, down: boolean): string => {
  const [x, y] = down ? [level, at] : [at, level];
  return `${(x * 100).toFixed(2)}% ${(y * 100).toFixed(2)}%`;
};

const toPolygon = (points: readonly Point[], down: boolean): string =>
  `polygon(${points.map((point) => corner(point, down)).join(", ")})`;

/** Everything between the band's fixed side and `line`. */
export const polygon = (line: readonly Point[], down: boolean): string =>
  toPolygon([{ at: 0, level: 0 }, ...line, { at: 1, level: 0 }], down);

/** Where `outer` reaches further than `inner`. Both come from `edge`, so their points line up. */
export const gap = (inner: readonly Point[], outer: readonly Point[], down: boolean): string =>
  toPolygon(
    [
      ...inner,
      ...outer.map((point, index) => ({ ...point, level: Math.max(point.level, inner[index]?.level ?? 0) })).toReversed(),
    ],
    down,
  );

/** `line` itself, drawn just inside the band so it is never cut off. */
export const strip = (line: readonly Point[], down: boolean): string =>
  toPolygon(
    [...line, ...line.toReversed().map((point) => ({ ...point, level: clamp(point.level - LINE) }))],
    down,
  );
