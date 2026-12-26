import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { type Report, toReport } from "../src/lib/model.ts";
import type { ReportData } from "../src/types.ts";

const FOLDER = resolve(import.meta.dirname, "../fixtures");

/** The shape is checked in tests/unit/test_report.py, against the models that wrote it. */
export const load = (name: string): Report =>
  toReport(JSON.parse(readFileSync(resolve(FOLDER, `${name}.json`), "utf8")) as ReportData);

export const names: readonly string[] = readdirSync(FOLDER)
  .filter((file) => file.endsWith(".json"))
  .map((file) => file.replace(".json", ""));
