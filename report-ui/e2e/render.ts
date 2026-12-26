/** Renders the sample reports with the real Python code, so the tests see exactly what users get. */
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

export const PAGES = resolve(import.meta.dirname, "../test-results/pages");

export default function render(): void {
  const repository = resolve(import.meta.dirname, "../..");
  execFileSync("uv", ["run", "--no-sync", "python", "report-ui/fixtures/make.py", "--only-html", PAGES], {
    cwd: repository,
    stdio: "inherit",
  });
}
