/** The report's conclusions as sentences. Everything here comes from the analysis; nothing is re-decided. */
import type { Analysis, CaseChange, Change, Interval, ReportData, StepChange } from "../types.ts";
import type { Status } from "./cases.ts";
import { isZero, percent, plural, points, pointsNumber } from "./format.ts";

/** Above this share of unusable runs on a side, only a clear drop still counts (MAX_UNUSABLE in regressa/gate/decision.py). */
export const UNUSABLE_LIMIT = 0.1;

export type Tone = "bad" | "warn" | "good" | "plain";

export interface Headline {
  readonly tone: Tone;
  readonly lead: string;
  readonly rest: string;
}

const SCORE_WORDS: Record<Analysis["score_name"], string> = {
  pass_rate: "correct answers",
  f1: "F1",
  precision: "precision",
  recall: "recall",
};

/** What the score is, for people who have not met it before. */
export const SCORE_MEANING: Record<Analysis["score_name"], string> = {
  pass_rate: "Correct answers are runs that passed every check.",
  f1: "F1 is one number for two things: how much of what was reported is right, and how much of what is right was reported.",
  precision: "Precision is the share of reported items that are right.",
  recall: "Recall is the share of right items that were reported.",
};

export const scoreWords = (analysis: Analysis): string => SCORE_WORDS[analysis.score_name];

const firstReason = (analysis: Analysis): string => analysis.verdict.reasons[0] ?? "";

/**
 * Cases that must pass, mostly passed before, and now fail every run.
 * The same rule as `_broken_must_pass` in regressa/gate/decision.py; a test compares the two.
 */
export function brokenMustPass({ analysis, run }: ReportData): readonly CaseChange[] {
  const enough = run.versions.length === 1 ? 1 : Math.min(run.config.trials, 2);
  return analysis.cases.filter(
    (item) =>
      item.must_pass &&
      item.candidate_passed === 0 &&
      item.candidate_total >= enough &&
      (run.versions.length === 1 || 2 * item.base_passed > item.base_total),
  );
}

const moved = (what: string, change: number): string =>
  `${what} ${change < 0 ? "fell" : "rose"} ${points(change)}`;

/** The whole interval is below the allowed drop, as in `fell_too_far` in regressa/gate/decision.py. */
const fellTooFar = ({ analysis: { score }, run }: ReportData): boolean =>
  score.interval !== null && score.interval.high * 100 < -run.config.allowed_drop;

function failed(data: ReportData): Headline {
  const { analysis } = data;
  if (fellTooFar(data) && analysis.score.difference !== null) {
    return { tone: "bad", lead: "Worse", rest: moved(scoreWords(analysis), analysis.score.difference) };
  }
  const broken = brokenMustPass(data).length;
  if (broken > 0) {
    const rest = broken === 1 ? "a must-pass case now fails every run" : `${broken} must-pass cases now fail every run`;
    return { tone: "bad", lead: "Worse", rest };
  }
  return { tone: "bad", lead: "Failed", rest: firstReason(analysis) };
}

function passed(data: ReportData): Headline {
  const { analysis } = data;
  const { base, candidate, difference, interval } = analysis.score;
  const what = scoreWords(analysis);
  if (difference === null) return { tone: "good", lead: "No drop found", rest: firstReason(analysis) };
  if (isZero(difference)) return { tone: "good", lead: "No drop found", rest: `${what} stayed at ${percent(candidate)}` };
  if (difference < 0) {
    return {
      tone: "good",
      lead: "Within the allowed drop",
      rest: `${moved(what, difference)}, and ${plural(data.run.config.allowed_drop, "point is", "points are")} allowed`,
    };
  }
  if (interval !== null && interval.low > 0) return { tone: "good", lead: "Better", rest: moved(what, difference) };
  return { tone: "good", lead: "No drop found", rest: `${what} went from ${percent(base)} to ${percent(candidate)}` };
}

function warned({ analysis }: ReportData): Headline {
  const { difference } = analysis.score;
  const rest =
    difference !== null && difference < 0
      ? `${moved(scoreWords(analysis), difference)}, which could be chance`
      : firstReason(analysis);
  return { tone: "warn", lead: "Maybe worse", rest };
}

function invalid({ analysis }: ReportData): Headline {
  const tooMany = Object.values(analysis.errored).some((share) => share > UNUSABLE_LIMIT);
  return { tone: "warn", lead: "No verdict", rest: tooMany ? "too many runs could not be used" : "too few runs could be used" };
}

function single(data: ReportData): Headline {
  const { analysis } = data;
  const { candidate } = analysis.score;
  if (candidate === null) return { tone: "plain", lead: "No score", rest: firstReason(analysis) };
  const what = analysis.score_name === "pass_rate" ? "of answers were correct" : scoreWords(analysis);
  return { tone: analysis.verdict.result === "FAIL" ? "bad" : "plain", lead: percent(candidate), rest: what };
}

export function headline(data: ReportData): Headline {
  const { result } = data.analysis.verdict;
  if (result === "INVALID") return invalid(data);
  if (data.run.versions.length === 1) return single(data);
  if (result === "FAIL") return failed(data);
  return result === "WARN" ? warned(data) : passed(data);
}

const side = (change: number): string =>
  isZero(change) ? "no change" : `${change < 0 ? "a fall" : "a rise"} of ${points(change)}`;

/** What the score did when it is not what failed the comparison. */
function overall({ analysis }: ReportData): string {
  const { base, candidate, difference } = analysis.score;
  const what = scoreWords(analysis);
  if (difference === null || difference >= 0) return `Overall, ${what} did not fall.`;
  return `Overall, ${what} went from ${percent(base)} to ${percent(candidate)}, which could still be chance.`;
}

/** The one or two sentences under the headline. */
export function because(data: ReportData): string {
  const { score, blame, verdict } = data.analysis;
  if (verdict.result === "INVALID") return verdict.reasons.join(" ");
  if (data.run.versions.length === 1) {
    if (verdict.result === "FAIL" || !score.interval) return verdict.reasons.join(" ");
    return `The real share is likely between ${percent(score.interval.low)} and ${percent(score.interval.high)}.`;
  }
  const range = score.interval ? `The real change is likely ${intervalWords(score.interval)}.` : "";
  if (verdict.result === "FAIL") return fellTooFar(data) ? (blame?.reason ?? range) : overall(data);
  return [range, verdict.result === "WARN" || blame?.step ? blame?.reason : ""].filter(Boolean).join(" ");
}

/** The interval as a sentence: "between a fall of 12 points and a rise of 3 points". */
export function intervalWords({ low, high }: Interval): string {
  if (pointsNumber(low) === pointsNumber(high) && low * high > 0) return side(low);
  if (low < 0 && high < 0 && !isZero(high)) {
    return `a fall of between ${pointsNumber(high)} and ${points(low)}`;
  }
  if (low > 0 && high > 0 && !isZero(low)) return `a rise of between ${pointsNumber(low)} and ${points(high)}`;
  if (isZero(low) && isZero(high)) return "no change at all";
  return `between ${side(low)} and ${side(high)}`;
}

export type StepState = "broke" | "also-broke" | "down" | "same" | "up" | "better" | "unchecked";

export function stepState(step: StepChange, firstBroken: string | null): StepState {
  if (step.broke) return step.step === firstBroken || firstBroken === null ? "broke" : "also-broke";
  const { difference, interval } = step.change;
  if (difference === null) return "unchecked";
  if (isZero(difference)) return "same";
  if (difference < 0) return "down";
  return interval !== null && interval.low > 0 ? "better" : "up";
}

export const STEP_WORDS: Record<StepState, string> = {
  broke: "Broke here",
  "also-broke": "Also fell",
  down: "Lower, could be chance",
  same: "Unchanged",
  up: "Higher, could be chance",
  better: "Better",
  unchecked: "Not enough runs to say",
};

export const STATUS_WORDS: Record<Status, string> = {
  lost: "Lost",
  gained: "Gained",
  same: "Similar",
  unknown: "Unknown",
  failing: "Failed a run",
  passing: "Passed",
};

export const STATUS_MEANING: Record<Status, string> = {
  lost: "at least half of its runs went from right to wrong",
  gained: "at least half of its runs went from wrong to right",
  same: "moved by less than half of its runs, or not at all",
  unknown: "no usable runs on one side",
  failing: "at least one run failed a check",
  passing: "every usable run passed every check",
};

interface MetricInfo {
  readonly label: string;
  readonly unit: "share" | "seconds" | "usd" | "number";
  /** null when neither direction is better in itself. */
  readonly better: "higher" | "lower" | null;
}

const METRICS: Readonly<Record<string, MetricInfo>> = {
  pass_rate: { label: "Correct answers", unit: "share", better: "higher" },
  precision: { label: "Precision", unit: "share", better: "higher" },
  recall: { label: "Recall", unit: "share", better: "higher" },
  f1: { label: "F1", unit: "share", better: "higher" },
  seconds: { label: "Time", unit: "seconds", better: "lower" },
  usd: { label: "Cost", unit: "usd", better: "lower" },
  input_tokens: { label: "Tokens sent", unit: "number", better: null },
  output_tokens: { label: "Tokens received", unit: "number", better: null },
  requests: { label: "Model calls", unit: "number", better: null },
};

export function metricInfo(name: string): MetricInfo {
  const known = Object.hasOwn(METRICS, name) ? METRICS[name] : undefined;
  if (known) return known;
  const words = name.replaceAll("_", " ");
  return { label: words.charAt(0).toUpperCase() + words.slice(1), unit: "number", better: null };
}

export const hasNumbers = (change: Change): boolean => change.base !== null || change.candidate !== null;
