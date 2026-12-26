import { describe, expect, test } from "vitest";
import {
  asText,
  date,
  duration,
  percent,
  plural,
  points,
  preview,
  sentence,
  signedPoints,
  signedPointsWords,
  usd,
  visible,
} from "../src/lib/format.ts";

describe("percent", () => {
  test.each([
    [0, "0%"],
    [0.547, "55%"],
    [1, "100%"],
    [0.996, "99.6%"],
    [0.99999, ">99.9%"],
    [0.004, "0.4%"],
    [0.00001, "<0.1%"],
    [null, "–"],
  ])("writes %s as %s, without rounding up to everything or down to nothing", (rate, text) => {
    expect(percent(rate)).toBe(text);
  });
});

test("points keep one decimal only when small, and one point is singular", () => {
  expect([-0.306, 0.01, -0.004, 0].map(points)).toEqual(["31 points", "1 point", "0.4 points", "0 points"]);
  expect([-0.306, 0.02, 0, null].map(signedPoints)).toEqual(["−31", "+2", "0", "–"]);
  expect([-0.36, 0.01, 0].map(signedPointsWords)).toEqual(["−36 points", "+1 point", "No change"]);
});

test("durations use the unit people would", () => {
  const written = [850, 1440, 59_960, 84_000, 120_000].map((ms) => duration(ms).replaceAll("\u00a0", " "));
  expect(written).toEqual(["850 ms", "1.4 s", "1 min", "1 min 24 s", "2 min"]);
});

test("small costs keep two digits that matter", () => {
  expect([0, 0.000027, 0.0342, 1.5, 1234.5].map(usd)).toEqual(["$0", "$0.000027", "$0.034", "$1.50", "$1,234.50"]);
});

test("counts agree with their word", () => {
  expect([plural(1, "case"), plural(1200, "case"), plural(2, "point is", "points are")]).toEqual([
    "1 case",
    "1,200 cases",
    "2 points are",
  ]);
});

test("a date that cannot be read is shown as it is", () => {
  expect(date("yesterday")).toBe("yesterday");
  expect(date("2026-12-20T09:42:10+00:00")).toContain("2026");
});

test("text stays text and everything else becomes indented JSON", () => {
  expect(asText("a\nb")).toBe("a\nb");
  expect(asText({ a: [1, null] })).toBe('{\n  "a": [\n    1,\n    null\n  ]\n}');
});

describe("preview", () => {
  test("shows a lone text field without its JSON", () => {
    expect(preview({ question: "How long?\n  Really?" })).toBe("How long? Really?");
  });
  test("shows other input as compact JSON", () => {
    expect(preview({ a: 1, b: "x" })).toBe('{"a":1,"b":"x"}');
    expect(preview(null)).toBe("null");
  });
  test("cuts between whole characters", () => {
    expect(preview("🧪".repeat(5), 3)).toBe("🧪🧪🧪…");
  });
});

test("hidden and direction-changing characters are made visible, and needed ones are kept", () => {
  expect(visible("a\u202eb\u200bc\u0007")).toBe("a‹U+202E›b‹U+200B›c‹U+0007›");
  expect(visible("👩‍👩‍👧 می‌خواهم\r\n\tz")).toBe("👩‍👩‍👧 می‌خواهم\n\tz");
});

test("fragments become sentences without doubled punctuation", () => {
  expect(sentence("does not contain '30 days'")).toBe("Does not contain '30 days'");
  expect(sentence("exit code 1")).toBe("Exit code 1.");
  expect(sentence("[cut, 5 more characters]")).toBe("[cut, 5 more characters]");
});
