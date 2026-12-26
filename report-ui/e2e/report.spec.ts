import { expect, open, openAll, sidewaysScroll, test } from "./helpers.ts";

test.describe("overview", () => {
  test("says the result, the step and how sure it is", async ({ page }) => {
    await open(page, "rerank-broke");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Worse: correct answers fell 31 points");
    await expect(page).toHaveTitle("Worse: correct answers fell 31 points · Regressa");
    const broken = page.getByRole("listitem").filter({ hasText: "Broke here" });
    await expect(broken).toHaveCount(1);
    await expect(broken.getByRole("heading")).toHaveText("rerank");
    await expect(broken).toContainText("100%");
    await expect(broken).toContainText("64%");
    await expect(page.getByText("a fall of between 10 and 51 points")).toBeVisible();
    await expect(page.getByText(/a drop smaller than about 28 points/)).toBeVisible();
  });

  test("filters by result, tag and text, and keeps them in the address", async ({ page }) => {
    await open(page, "rerank-broke");
    const rows = page.getByRole("table").first().locator("tbody tr");
    await expect(rows).toHaveCount(24);
    await page.getByRole("button", { name: "Lost 9" }).click();
    await expect(rows).toHaveCount(9);
    await page.getByLabel("Tag").selectOption("refunds");
    await expect(rows).toHaveCount(2);
    await page.getByLabel("Search").fill("boots");
    await expect(rows).toHaveCount(1);
    await expect(page.getByRole("status")).toContainText("Showing 1 of 24 cases");
    expect(new URL(page.url()).hash).toBe("#/?status=lost&tag=refunds&text=boots");
    await page.reload();
    await expect(rows).toHaveCount(1);
    await page.getByLabel("Search").fill("nothing like this");
    await expect(page.getByRole("status")).toContainText("Showing 0 of 24 cases");
    await page.getByRole("button", { name: "Show all" }).click();
    await expect(rows).toHaveCount(24);
  });

  test("leads from a step to the cases it lost", async ({ page }) => {
    await open(page, "rerank-broke");
    await page.getByRole("link", { name: "9 cases lost here" }).click();
    await expect(page.getByRole("status")).toContainText("Showing 9 of 24 cases lost at rerank");
    await expect(page.getByRole("heading", { name: "Cases" })).toBeInViewport();
  });

  test("a single run has no words or columns about comparing", async ({ page }) => {
    for (const hash of ["", "#/case/refund-window", "#/about"]) {
      await open(page, "single", hash);
      const text = await page.locator("main").innerText();
      expect(text).not.toMatch(/\b(old|new|worse|lost|gained|before|change)\b/i);
    }
  });
});

test.describe("case", () => {
  test("opens on the example, at the step that broke", async ({ page }) => {
    await open(page, "rerank-broke");
    await page.getByRole("link", { name: "See a run that passed beside one that failed" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("refund-window");
    const open_ = page.locator("details[open]");
    await expect(open_).toHaveCount(1);
    await expect(open_).toContainText("Goes wrong here first");
    await expect(open_).toContainText("Does not contain");
    await expect(open_.locator("del").first()).toBeVisible();
  });

  test("other runs can be picked, linked and left with the back button", async ({ page }) => {
    await open(page, "rerank-broke", "#/case/two-parcels");
    await expect(page.getByRole("heading", { name: "Old run 1 beside new run 2" })).toBeVisible();
    await page.getByRole("link", { name: /Run 1 passed/ }).last().click();
    await expect(page.getByRole("heading", { name: "Old run 1 beside new run 1" })).toBeVisible();
    expect(new URL(page.url()).hash).toBe("#/case/two-parcels?old=1&new=1");
    await page.goBack();
    await expect(page.getByRole("heading", { name: "Old run 1 beside new run 2" })).toBeVisible();
  });

  test("tool and model calls open on demand", async ({ page }) => {
    await open(page, "rerank-broke", "#/case/refund-window");
    const call = page.locator(".calls details").filter({ hasText: "Model" }).first();
    await expect(call.getByText("Request")).toHaveCount(0);
    await call.locator("summary").click();
    await expect(call.getByText("Request")).toBeVisible();
    await expect(call).toContainText("Answer using only these help pages");
  });

  test("an unknown case says so", async ({ page }) => {
    await open(page, "rerank-broke", "#/case/not-here");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("No case named not-here");
  });
});

test("going back returns to the same place in the list", async ({ page }) => {
  await open(page, "large");
  await page.getByRole("link", { name: "open-tuesday-3" }).scrollIntoViewIfNeeded();
  const before = await page.evaluate(() => window.scrollY);
  expect(before).toBeGreaterThan(1000);
  await page.getByRole("link", { name: "open-tuesday-3" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("open-tuesday-3");
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await page.goBack();
  await expect(page.locator(".cases tbody tr")).toHaveCount(200);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(before);
});

test("200 cases with 2,000 runs open and filter quickly", async ({ page }) => {
  await open(page, "large");
  const shown = await page.evaluate(() => performance.now());
  expect(shown, "milliseconds until the page was drawn").toBeLessThan(8000);
  await page.getByLabel("Search").fill("refund-window-7");
  await expect(page.locator(".cases tbody tr")).toHaveCount(1);
  expect(await sidewaysScroll(page)).toBeLessThanOrEqual(0);
});

test.describe("theme", () => {
  test("can be switched, and the choice survives a reload", async ({ page }) => {
    await open(page, "pass");
    const background = () => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);
    const light = await background();
    await page.getByRole("button", { name: "Dark theme" }).click();
    expect(await background()).not.toBe(light);
    await page.reload();
    await expect(page.getByRole("button", { name: "Light theme" })).toBeVisible();
  });

  test("still works when storage is not available", async ({ page }) => {
    await page.addInitScript(() => {
      Object.defineProperty(window, "localStorage", {
        get: () => {
          throw new DOMException("denied", "SecurityError");
        },
      });
    });
    await open(page, "pass");
    await page.getByRole("button", { name: "Dark theme" }).click();
    await expect(page.getByRole("button", { name: "Light theme" })).toBeVisible();
  });
});

test("everything can be reached and used with the keyboard alone", async ({ page }) => {
  await open(page, "rerank-broke");
  const focused = () => page.evaluate(() => document.activeElement?.textContent?.trim() ?? "");
  await page.keyboard.press("Tab");
  expect(await focused()).toBe("Skip to the report");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await page.keyboard.press("Tab");
  expect(await focused()).toBe("refund-window");
  const outline = await page.evaluate(() => getComputedStyle(document.activeElement as Element).outlineStyle);
  expect(outline).toBe("solid");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("refund-window");

  const summary = page.locator("summary").filter({ hasText: "retrieve" });
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("details").filter({ has: summary })).toHaveAttribute("open", "");
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Worse");
});

test.describe("hostile output", () => {
  const ATTACK = "</script><img src=x onerror=\"document.title='broken'\"><!--<script>document.title='broken'</script>";

  test("is shown as text and never runs", async ({ page }) => {
    for (const hash of ["", "#/case/markup", "#/case/crash", "#/about"]) {
      await open(page, "nasty", hash);
      await openAll(page);
      await expect(page).not.toHaveTitle("broken");
      expect(await page.locator("img, iframe, object, embed").count()).toBe(0);
      expect(await page.locator("script").count()).toBe(2);
      expect(await page.locator("main").innerText()).toContain(ATTACK);
    }
  });

  test("never becomes a link that leaves the report", async ({ page }) => {
    for (const hash of ["", "#/case/markup"]) {
      await open(page, "nasty", hash);
      const links = await page.locator("a").evaluateAll((all) => all.map((a) => a.getAttribute("href") ?? ""));
      expect(links.filter((href) => !href.startsWith("#"))).toEqual([]);
    }
  });

  test("the page's own policy blocks scripts that are not part of it", async ({ page, problems }) => {
    await open(page, "nasty");
    const ran = await page.evaluate(() => {
      const script = document.createElement("script");
      try {
        script.text = "window.ran = true";
        document.head.append(script);
      } catch {
        return false;
      }
      return "ran" in window;
    });
    expect(ran).toBe(false);
    expect(problems.length).toBeGreaterThan(0);
    problems.length = 0;
  });

  test("long text is cut where it says so, and hidden characters show their code", async ({ page }) => {
    await open(page, "nasty", "#/case/markup");
    await openAll(page);
    await expect(page.getByText(/\[cut, [\d,]+ more characters\]/).first()).toBeVisible();
    await expect(page.getByText("‹U+202E›gnp.exe").first()).toBeVisible();
    await expect(page.getByText("12345678901234567890").first()).toBeVisible();
    await expect(page.getByRole("button", { name: /Show \d+ lines that did not change/ }).first()).toBeVisible();
  });
});

test("follows the reader's wish for less motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page, "rerank-broke");
  const moving = await page.evaluate(
    () => [...document.querySelectorAll("*")].filter((e) => getComputedStyle(e).transitionDuration !== "0s").length,
  );
  expect(moving).toBe(0);
});

test("prints on white, without the controls", async ({ page }) => {
  await open(page, "rerank-broke");
  const background = () => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);
  const light = await background();
  await page.getByRole("button", { name: "Dark theme" }).click();
  await page.emulateMedia({ media: "print" });
  expect(await background()).toBe(light);
  await expect(page.getByLabel("Search")).toBeHidden();
  await expect(page.getByRole("button", { name: "Light theme" })).toBeHidden();
  await expect(page.locator(".cases tbody tr")).toHaveCount(24);
});
