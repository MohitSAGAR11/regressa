/** Numbers, times and values as text. Rates come in as fractions from 0 to 1. */
import type { Json } from "../types.ts";

const MINUS = "\u2212";
/** Keeps a number and its unit on one line. */
const NBSP = "\u00a0";
const whole = new Intl.NumberFormat("en", { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat("en", { maximumFractionDigits: 1 });
const small = new Intl.NumberFormat("en", { maximumSignificantDigits: 2 });
const cents = new Intl.NumberFormat("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const dates = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });

export const NO_VALUE = "\u2013";

export const count = (value: number): string => whole.format(value);

export const plural = (value: number, one: string, many = `${one}s`): string =>
  `${count(value)} ${value === 1 ? one : many}`;

/** 0.547 as "55%". Never rounds something short of everything up to 100%, or down to 0%. */
export function percent(rate: number | null): string {
  if (rate === null) return NO_VALUE;
  const value = rate * 100;
  const rounded = Math.round(value);
  if (rounded === 100 && value < 100) return value > 99.9 ? ">99.9%" : `${oneDecimal.format(value)}%`;
  if (rounded === 0 && value > 0) return value < 0.1 ? "<0.1%" : `${oneDecimal.format(value)}%`;
  return `${rounded}%`;
}

/** The size of a change, without its direction: "14" or, below one point, "0.4". */
export function pointsNumber(change: number): string {
  const value = Math.abs(change * 100);
  return value < 0.95 ? oneDecimal.format(value) : whole.format(value);
}

export function points(change: number): string {
  const value = pointsNumber(change);
  return `${value} ${value === "1" ? "point" : "points"}`;
}

export const isZero = (change: number): boolean => pointsNumber(change) === "0";

export function signedPoints(change: number | null): string {
  if (change === null) return NO_VALUE;
  if (isZero(change)) return "0";
  return `${change < 0 ? MINUS : "+"}${pointsNumber(change)}`;
}

/** "+1 point", "−36 points", or "No change". */
export function signedPointsWords(change: number): string {
  return isZero(change) ? "No change" : `${change < 0 ? MINUS : "+"}${points(change)}`;
}

export function duration(ms: number): string {
  if (ms < 1000) return `${whole.format(ms)}${NBSP}ms`;
  const seconds = ms / 1000;
  if (seconds < 59.95) return `${oneDecimal.format(seconds)}${NBSP}s`;
  const total = Math.round(seconds);
  const rest = total % 60;
  return `${whole.format(Math.floor(total / 60))}${NBSP}min${rest ? ` ${rest}${NBSP}s` : ""}`;
}

export function usd(value: number): string {
  if (value === 0) return "$0";
  return `$${value < 0.1 ? small.format(value) : cents.format(value)}`;
}

export function date(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : dates.format(parsed);
}

export const shortCommit = (commit: string): string => commit.slice(0, 7);

/** An app's output as text: strings as they are, everything else as indented JSON. */
export const asText = (value: Json): string => (typeof value === "string" ? value : JSON.stringify(value, null, 2));

// Characters that change how text around them looks, or that cannot be seen.
// Joiners and direction marks that ordinary Persian, Hindi or emoji need are left alone.
const HIDDEN = /[\u0000-\u0008\u000B-\u001F\u007F-\u009F\u00AD\u200B\u2028-\u202E\u2060-\u2069\uFEFF]/g;

/** Shows invisible and direction-changing characters as their code, so two outputs never look falsely equal. */
export const visible = (text: string): string =>
  text
    .replaceAll("\r\n", "\n")
    .replaceAll(HIDDEN, (c) => `‹U+${c.charCodeAt(0).toString(16).toUpperCase().padStart(4, "0")}›`);

/** One line that hints at a case's input. A lone text field is shown without its JSON. */
export function preview(value: Json, length = 160): string {
  const fields = typeof value === "object" && value !== null && !Array.isArray(value) ? Object.values(value) : [value];
  const [only] = fields;
  const text = fields.length === 1 && typeof only === "string" ? only : (JSON.stringify(value) ?? "");
  const line = visible(text.replaceAll(/\s+/g, " ").trim());
  const characters = Array.from(line.slice(0, length * 4));
  return characters.length > length ? `${characters.slice(0, length).join("")}…` : line;
}

/** Starts with a capital and ends with a full stop, for details that checks write as fragments. */
export function sentence(text: string): string {
  const trimmed = text.trim();
  const ended = /[.!?…\])'"`]$/.test(trimmed) ? trimmed : `${trimmed}.`;
  return ended.charAt(0).toUpperCase() + ended.slice(1);
}
