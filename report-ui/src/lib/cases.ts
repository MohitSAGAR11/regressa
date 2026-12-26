/** The rows of the case table: what each shows, in which order, and which are left after filtering. */
import type { Case, CaseChange, Trial } from "../types.ts";
import { preview } from "./format.ts";
import { failedStep, type Report } from "./model.ts";

/** Compared runs use the first four. A single run can only say whether a case passed. */
export type Status = "lost" | "gained" | "same" | "unknown" | "failing" | "passing";

export interface CaseRow {
  readonly id: string;
  readonly change: CaseChange;
  readonly status: Status;
  readonly preview: string;
  readonly tags: readonly string[];
  readonly old: readonly Trial[];
  readonly new: readonly Trial[];
  /** Where the new version's failing runs most often went wrong first. */
  readonly failsAt: { readonly step: string; readonly runs: number } | null;
  readonly searchable: string;
}

export interface Filters {
  readonly status: Status | null;
  readonly tag: string | null;
  readonly step: string | null;
  readonly text: string;
}

export const NO_FILTERS: Filters = { status: null, tag: null, step: null, text: "" };

const ORDER: readonly Status[] = ["lost", "gained", "failing", "unknown", "same", "passing"];

function statusOf(change: CaseChange, comparing: boolean): Status {
  if (comparing) return change.outcome;
  if (change.candidate_total === 0) return "unknown";
  return change.candidate_passed === change.candidate_total ? "passing" : "failing";
}

function mostCommonFailure(trials: readonly Trial[], steps: readonly string[]): CaseRow["failsAt"] {
  const failed = trials.map((trial) => failedStep(trial, steps));
  return steps
    .map((step) => ({ step, runs: failed.filter((at) => at === step).length }))
    .reduce<CaseRow["failsAt"]>((most, next) => (next.runs > (most?.runs ?? 0) ? next : most), null);
}

const passShare = (change: CaseChange): number =>
  change.candidate_total === 0 ? 1 : change.candidate_passed / change.candidate_total;

function toRow(report: Report, cases: ReadonlyMap<string, Case>, change: CaseChange): CaseRow {
  const item = cases.get(change.case_id);
  const input = item === undefined ? "" : preview(item.input);
  const tags = item?.tags ?? [];
  const trials = report.new.get(change.case_id) ?? [];
  return {
    id: change.case_id,
    change,
    status: statusOf(change, report.comparing),
    preview: input,
    tags,
    old: report.old.get(change.case_id) ?? [],
    new: trials,
    failsAt: mostCommonFailure(trials, report.steps),
    searchable: [change.case_id, input, ...tags].join("\n").toLocaleLowerCase(),
  };
}

/** Lost first, then gained, then the rest. Within a group: must-pass cases, then the worst. */
export function caseRows(report: Report): readonly CaseRow[] {
  const cases = new Map(report.data.run.cases.map((item) => [item.id, item]));
  return report.data.analysis.cases
    .map((change) => toRow(report, cases, change))
    .toSorted(
      (a, b) =>
        ORDER.indexOf(a.status) - ORDER.indexOf(b.status) ||
        Number(b.change.must_pass) - Number(a.change.must_pass) ||
        passShare(a.change) - passShare(b.change),
    );
}

/** `lostAt` maps a step to the cases it lost, as the analysis lists them. */
export function filterRows(
  rows: readonly CaseRow[],
  filters: Filters,
  lostAt: ReadonlyMap<string, readonly string[]>,
): readonly CaseRow[] {
  const words = filters.text.toLocaleLowerCase().split(/\s+/).filter(Boolean);
  const lost = filters.step === null ? null : (lostAt.get(filters.step) ?? []);
  return rows.filter(
    (row) =>
      (filters.status === null || row.status === filters.status) &&
      (filters.tag === null || row.tags.includes(filters.tag)) &&
      (lost === null || lost.includes(row.id)) &&
      words.every((word) => row.searchable.includes(word)),
  );
}

export const statusCounts = (rows: readonly CaseRow[]): ReadonlyMap<Status, number> =>
  new Map(ORDER.map((status) => [status, rows.filter((row) => row.status === status).length]));

export const allTags = (rows: readonly CaseRow[]): readonly string[] =>
  [...new Set(rows.flatMap((row) => row.tags))].toSorted((a, b) => a.localeCompare(b));
