import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { expect, type Page, test as base } from "@playwright/test";
import { PAGES } from "./render.ts";

export const address = (name: string, hash = ""): string =>
  pathToFileURL(resolve(PAGES, `${name}.html`)).href + hash;

/** Every test also fails on a console message, a page error, a dialog, or any request but the file itself. */
export const test = base.extend<{ problems: string[] }>({
  problems: [
    async ({ page }, use) => {
      const problems: string[] = [];
      page.on("console", (message) => problems.push(`console ${message.type()}: ${message.text()}`));
      page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
      page.on("dialog", (dialog) => {
        problems.push(`dialog: ${dialog.message()}`);
        void dialog.dismiss();
      });
      page.on("request", (request) => {
        const { protocol, pathname } = new URL(request.url());
        const own = (protocol === "file:" && pathname.endsWith(".html")) || protocol === "data:";
        if (!own) problems.push(`request: ${request.url()}`);
      });
      await use(problems);
      expect(problems).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

export async function open(page: Page, name: string, hash = ""): Promise<void> {
  await page.goto(address(name, hash));
  await page.locator("h1").waitFor();
}

/** Opens every closed part, one at a time, because each click changes which ones are closed. */
export async function openAll(page: Page): Promise<void> {
  const closed = page.locator("details:not([open]) > summary");
  while ((await closed.count()) > 0) await closed.first().click();
}

export const sidewaysScroll = (page: Page): Promise<number> =>
  page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
