/** One old and one new run of a case, compared step by step. */
import type { CheckResult, Trial } from "../types.ts";
import { asText } from "./format.ts";
import { checksAt, failedStep, type Mark, markOf, type Report, type StepOutput, stepOutput } from "./model.ts";

export interface StepSide {
  readonly output: StepOutput;
  readonly checks: readonly CheckResult[];
  /** null when the step has no checks, so nothing is known. */
  readonly mark: Mark | null;
}

export interface StepPair {
  readonly step: string;
  readonly old: StepSide | null;
  readonly new: StepSide | null;
  readonly same: boolean;
}

export interface Pair {
  readonly steps: readonly StepPair[];
  /** The step to look at first: where a run went wrong, or else where the outputs first differ. */
  readonly focus: string | null;
  readonly why: "failed" | "differs" | null;
}

function sideOf(trial: Trial, step: string, names: readonly string[]): StepSide {
  const final = names.at(-1) ?? step;
  const checks = checksAt(trial, step);
  const stoppedAt = failedStep(trial, names);
  const has = (status: CheckResult["status"]) => checks.some((check) => check.status === status);
  const mark = (): Mark | null => {
    if (has("errored")) return "errored";
    if (has("failed") || stoppedAt === step) return "failed";
    return checks.length === 0 ? null : "passed";
  };
  return { output: stepOutput(trial, step, final), checks, mark: mark() };
}

const text = (output: StepOutput): string | null => (output.reported ? asText(output.value) : null);

export function pairUp(old: Trial | null, next: Trial | null, names: readonly string[]): Pair {
  const steps = names.map((step): StepPair => {
    const [left, right] = [old && sideOf(old, step, names), next && sideOf(next, step, names)];
    return { step, old: left, new: right, same: left !== null && right !== null && text(left.output) === text(right.output) };
  });
  const failures = [old, next].flatMap((trial) => (trial ? [failedStep(trial, names)] : []));
  const failed = names.find((name) => failures.includes(name));
  if (failed !== undefined) return { steps, focus: failed, why: "failed" };
  const differs = old && next ? steps.find((pair) => !pair.same) : undefined;
  return { steps, focus: differs?.step ?? null, why: differs ? "differs" : null };
}

const at = (trials: readonly Trial[], number: number | null): Trial | undefined =>
  number === null ? undefined : trials.find((trial) => trial.key.trial === number);

/**
 * Which runs to open: the ones in the address, then the example the analysis picked,
 * then a passing old run beside a failing new one, then whatever there is.
 */
export function pickRuns(
  report: Report,
  id: string,
  asked: { readonly old: number | null; readonly new: number | null },
): { readonly old: Trial | null; readonly new: Trial | null } {
  const example = report.data.analysis.blame?.example;
  const shown = example?.case_id === id ? example : null;
  const old = report.old.get(id) ?? [];
  const next = report.new.get(id) ?? [];
  const failing = next.find((trial) => markOf(trial) === "failed");
  const passing = old.find((trial) => markOf(trial) === "passed");
  return {
    old: at(old, asked.old) ?? at(old, shown?.base_trial ?? null) ?? passing ?? old[0] ?? null,
    new: at(next, asked.new) ?? at(next, shown?.candidate_trial ?? null) ?? failing ?? next[0] ?? null,
  };
}
