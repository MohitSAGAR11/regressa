import { describe, expect, test } from "vitest";
import { caseRows, filterRows, NO_FILTERS, statusCounts } from "../src/lib/cases.ts";
import { failedStep, flowOf, markOf, toReport } from "../src/lib/model.ts";
import { pairUp, pickRuns } from "../src/lib/pair.ts";
import { because, brokenMustPass, headline, intervalWords, stepState } from "../src/lib/words.ts";
import type { ReportData } from "../src/types.ts";
import { load, names } from "./fixtures.ts";

const shop = load("rerank-broke");
const lostAt = new Map(shop.data.analysis.steps.map((step) => [step.step, step.lost_cases]));

const withScore = (
  result: ReportData["analysis"]["verdict"]["result"],
  difference: number,
  interval: readonly [number, number],
  allowed = 0,
): ReportData => {
  const { run, analysis, ...rest } = load("pass").data;
  const [low, high] = interval;
  return {
    ...rest,
    run: { ...run, config: { ...run.config, allowed_drop: allowed } },
    analysis: {
      ...analysis,
      score: { base: 0.8, candidate: 0.8 + difference, difference, interval: { low, high } },
      verdict: { ...analysis.verdict, result },
    },
  };
};

describe("headline", () => {
  test.each([
    ["rerank-broke", "bad", "Worse: correct answers fell 31 points"],
    ["one-case", "bad", "Worse: a must-pass case now fails every run"],
    ["warn", "warn", "Maybe worse: correct answers fell 19 points, which could be chance"],
    ["pass", "good", "No drop found: correct answers went from 89% to 91%"],
    ["invalid", "warn", "No verdict: too many runs could not be used"],
    ["single", "bad", "64%: of answers were correct"],
  ])("%s", (name, tone, text) => {
    const { lead, rest, tone: found } = headline(load(name).data);
    expect([found, `${lead}: ${rest}`]).toEqual([tone, text]);
  });

  test.each([
    [withScore("PASS", 0.1, [0.02, 0.2]), "Better: correct answers rose 10 points"],
    [withScore("PASS", 0, [-0.1, 0.1]), "No drop found: correct answers stayed at 80%"],
    [withScore("PASS", -0.02, [-0.04, 0.01], 5), "Within the allowed drop: correct answers fell 2 points, and 5 points are allowed"],
    [withScore("PASS", -0.005, [-0.009, 0.01], 1), "Within the allowed drop: correct answers fell 0.5 points, and 1 point is allowed"],
  ])("other passes", (data, text) => {
    const { lead, rest } = headline(data);
    expect(`${lead}: ${rest}`).toBe(text);
  });
});

test("the sentence under the headline names the step, or says how sure the result is", () => {
  expect(because(shop.data)).toMatch(/^`rerank` passed 71 of 71 runs before and 45 of 71 now/);
  expect(because(load("pass").data)).toBe("The real change is likely between a fall of 9 points and a rise of 13 points.");
  expect(because(load("warn").data)).toContain("No step clearly got worse.");
  expect(because(load("one-case").data)).toBe(
    "Overall, correct answers went from 100% to 0%, which could still be chance.",
  );
});

test.each([
  [-0.5, -0.1, "a fall of between 10 and 50 points"],
  [0.1, 0.5, "a rise of between 10 and 50 points"],
  [-0.12, 0.03, "between a fall of 12 points and a rise of 3 points"],
  [-1, 0, "between a fall of 100 points and no change"],
  [-1, -1, "a fall of 100 points"],
  [0, 0, "no change at all"],
])("the interval from %d to %d in words", (low, high, text) => {
  expect(intervalWords({ low, high })).toBe(text);
});

describe.each(names)("%s", (name) => {
  const report = load(name);
  const { analysis, run } = report.data;

  test("runs are marked as the analysis marked them", () => {
    const passed = (id: string, side: "old" | "new") =>
      (report[side].get(id) ?? []).filter((trial) => markOf(trial) === "passed").length;
    for (const item of analysis.cases) {
      expect([passed(item.case_id, "old"), passed(item.case_id, "new")]).toEqual([item.base_passed, item.candidate_passed]);
    }
  });

  test("the must-pass cases shown are the ones the verdict names", () => {
    const named = analysis.verdict.reasons.filter((reason) => reason.startsWith("Must-pass case"));
    const shown = analysis.verdict.result === "FAIL" ? brokenMustPass(report.data) : [];
    expect(shown.map((item) => item.case_id)).toEqual(named.map((reason) => reason.split("`")[1]));
  });

  test("every case has a row, and the band ends at the runs that passed", () => {
    expect(caseRows(report)).toHaveLength(run.cases.length);
    const trials = run.trials.filter((trial) => trial.key.side === "candidate");
    const flow = flowOf(trials, report.steps);
    expect(flow.right.at(-1)).toBe(trials.filter((trial) => markOf(trial) === "passed").length);
    expect(flow.right.toSorted((a, b) => b - a)).toEqual(flow.right);
  });
});

describe("case rows", () => {
  test("lost come first, then gained, then the rest, with must-pass cases on top", () => {
    const rows = caseRows(shop);
    const order = rows.map((row) => row.status).filter((status, index, all) => status !== all[index - 1]);
    expect(order).toEqual(["lost", "gained", "same"]);
    expect(rows[0]?.id).toBe("refund-window");
    expect(rows[0]?.failsAt).toEqual({ step: "rerank", runs: 3 });
  });

  test("a single run lists failing cases first and never says lost", () => {
    const counts = statusCounts(caseRows(load("single")));
    expect(counts.get("lost")).toBe(0);
    expect(caseRows(load("single"))[0]?.status).toBe("failing");
  });

  test("filters by status, tag, step and every word of the text", () => {
    const rows = caseRows(shop);
    const ids = (filters: object) => filterRows(rows, { ...NO_FILTERS, ...filters }, lostAt).map((row) => row.id);
    expect(ids({})).toHaveLength(24);
    expect(ids({ status: "gained" })).toEqual(["colour-swap"]);
    expect(ids({ step: "rerank" })).toHaveLength(9);
    expect(ids({ step: "answer" })).toEqual([]);
    expect(ids({ status: "lost", tag: "refunds" })).toEqual(["refund-time", "refund-used"]);
    expect(ids({ text: "  SHOES canvas " })).toEqual(["canvas-wash"]);
  });
});

describe("a pair of runs", () => {
  test("opens on the example the analysis picked, at the step that broke", () => {
    const example = shop.data.analysis.blame?.example;
    const { old, new: next } = pickRuns(shop, "refund-window", { old: null, new: null });
    expect([old?.key.trial, next?.key.trial]).toEqual([example?.base_trial, example?.candidate_trial]);
    expect(pairUp(old, next, shop.steps)).toMatchObject({ focus: "rerank", why: "failed" });
  });

  test("shows the runs in the address, and ignores ones that do not exist", () => {
    expect(pickRuns(shop, "refund-window", { old: 2, new: 1 }).old?.key.trial).toBe(2);
    expect(pickRuns(shop, "refund-window", { old: 99, new: 99 }).new?.key.trial).toBe(0);
    expect(pickRuns(shop, "no-such-case", { old: null, new: null })).toEqual({ old: null, new: null });
  });

  test("points to the first difference when both runs passed", () => {
    const { old, new: next } = pickRuns(shop, "canvas-wash", { old: 0, new: 0 });
    expect(pairUp(old, next, shop.steps).why).toBe("differs");
  });

  test("a crash with no failed check is blamed on the final answer", () => {
    const nasty = load("nasty");
    const [crashed] = nasty.new.get("crash") ?? [];
    expect(crashed && failedStep(crashed, nasty.steps)).toBe("answer");
    expect(pairUp(null, crashed ?? null, nasty.steps).steps.at(-1)?.new).toMatchObject({ mark: "failed", checks: [] });
  });
});

test("a step is described by what its own interval allows", () => {
  const [retrieve, rerank] = shop.data.analysis.steps;
  if (!retrieve || !rerank) throw new Error("fixture has changed");
  expect(stepState(rerank, "rerank")).toBe("broke");
  expect(stepState(rerank, "retrieve")).toBe("also-broke");
  expect(stepState(retrieve, "rerank")).toBe("up");
  const none = { base: null, candidate: null, difference: null, interval: null };
  expect(stepState({ ...retrieve, change: none }, null)).toBe("unchecked");
});

test("a run stopped before anything finished still opens", () => {
  const { data } = shop;
  const empty = toReport({ ...data, run: { ...data.run, trials: [] } });
  expect(flowOf([], empty.steps)).toEqual({ usable: 0, right: [0, 0, 0] });
  expect(caseRows(empty)).toHaveLength(24);
});
