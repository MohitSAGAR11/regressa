/** Reading a run: which trials count, which passed, and where a failing one first went wrong. */
import type { CheckResult, Json, ReportData, Run, StepEvent, Trial, TrialKey } from "../types.ts";

export type Side = TrialKey["side"];

/** Must match OUTPUT_STEP in regressa/config/models.py. */
const OUTPUT_STEP = "output";

export type Mark = "passed" | "failed" | "errored";

export const stepNames = (run: Run): readonly string[] =>
  run.config.steps.length > 0 ? run.config.steps : [OUTPUT_STEP];

export const compares = (run: Run): boolean => run.versions.length === 2;

/** False when nothing can be concluded: an outage hit the app or a check. */
export const isUsable = (trial: Trial): boolean =>
  trial.status !== "errored" && trial.checks.every((check) => check.status !== "errored");

export function markOf(trial: Trial): Mark {
  if (!isUsable(trial)) return "errored";
  return trial.status === "ok" && trial.checks.every((check) => check.status === "passed") ? "passed" : "failed";
}

export type StepOutput = { readonly reported: true; readonly value: Json } | { readonly reported: false };

/** What a step produced. If it ran more than once, the last time counts. */
export function stepOutput(trial: Trial, step: string, finalStep: string): StepOutput {
  const event = trial.events.findLast((e): e is StepEvent => e.kind === "step" && e.step === step);
  if (event) return { reported: true, value: event.output };
  if (step === finalStep && trial.status === "ok") return { reported: true, value: trial.output };
  return { reported: false };
}

export const checksAt = (trial: Trial, step: string): readonly CheckResult[] =>
  trial.checks.filter((check) => check.step === step);

/**
 * The first step where a failing trial went wrong; null for one that passed or cannot be used.
 * As in regressa/analysis/blame.py, an app that stopped with no failed check is missing its final answer.
 */
export function failedStep(trial: Trial, steps: readonly string[]): string | null {
  if (markOf(trial) !== "failed") return null;
  return (
    steps.find((step) => checksAt(trial, step).some((check) => check.status === "failed")) ??
    steps.at(-1) ??
    OUTPUT_STEP
  );
}

export interface Flow {
  /** Trials that could be used. */
  readonly usable: number;
  /** After each step, how many of them were still right. */
  readonly right: readonly number[];
}

export function flowOf(trials: readonly Trial[], steps: readonly string[]): Flow {
  const usable = trials.filter(isUsable);
  const stops = usable.map((trial) => {
    const step = failedStep(trial, steps);
    return step === null ? steps.length : steps.indexOf(step);
  });
  return { usable: usable.length, right: steps.map((_, index) => stops.filter((stop) => stop > index).length) };
}

export type TrialsByCase = ReadonlyMap<string, readonly Trial[]>;

/** One side's trials for each case, in trial order. */
export function trialsByCase(run: Run, side: Side): TrialsByCase {
  const grouped = Map.groupBy(
    run.trials.filter((trial) => trial.key.side === side),
    (trial) => trial.key.case_id,
  );
  return new Map([...grouped].map(([id, trials]) => [id, trials.toSorted((a, b) => a.key.trial - b.key.trial)]));
}

/** The report's data plus everything several views need, worked out once. */
export interface Report {
  readonly data: ReportData;
  readonly comparing: boolean;
  readonly steps: readonly string[];
  readonly old: TrialsByCase;
  readonly new: TrialsByCase;
}

export const toReport = (data: ReportData): Report => ({
  data,
  comparing: compares(data.run),
  steps: stepNames(data.run),
  old: trialsByCase(data.run, "base"),
  new: trialsByCase(data.run, "candidate"),
});
