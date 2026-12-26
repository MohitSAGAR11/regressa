/** All views, in both themes and at three widths: no sideways scroll, and no accessibility problem axe can find. */
import AxeBuilder from "@axe-core/playwright";
import { expect, open, sidewaysScroll, test } from "./helpers.ts";

const VIEWS = [
  ["rerank-broke", ""],
  ["rerank-broke", "#/case/refund-window"],
  ["rerank-broke", "#/about"],
  ["pass", ""],
  ["warn", ""],
  ["invalid", ""],
  ["single", ""],
  ["single", "#/case/refund-window"],
  ["single", "#/about"],
  ["one-case", ""],
  ["nasty", ""],
  ["nasty", "#/case/markup"],
  ["nasty", "#/case/crash"],
  ["nasty", "#/case/never-ran"],
  ["nasty", "#/about"],
] as const;

for (const colorScheme of ["light", "dark"] as const) {
  test.describe(colorScheme, () => {
    test.use({ colorScheme });
    for (const [name, hash] of VIEWS) {
      test(`${name} ${hash || "#/"}`, async ({ page }) => {
        for (const width of [360, 768, 1440]) {
          await page.setViewportSize({ width, height: 900 });
          await open(page, name, hash);
          expect(await sidewaysScroll(page), `sideways scroll at ${width}`).toBeLessThanOrEqual(0);
          const { violations } = await new AxeBuilder({ page }).analyze();
          expect(violations.map((v) => [v.id, v.nodes.map((node) => node.html.slice(0, 160))]), `axe at ${width}`).toEqual([]);
        }
      });
    }
  });
}
