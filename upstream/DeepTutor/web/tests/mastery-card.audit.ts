import { expect, test } from "@playwright/test";

const url = process.env.MASTERY_AUDIT_URL;

test.describe("mastery open card", () => {
  test.describe.configure({ mode: "serial" });
  test.skip(!url, "set MASTERY_AUDIT_URL to a live mastery session");

  test("snapshot card stays visible and does not duplicate itself", async ({
    page,
  }) => {
    await page.goto(url!, { waitUntil: "domcontentloaded" });
    const fallback = page.locator('[data-testid="mastery-pending-fallback"]');
    await expect(fallback).toBeVisible({ timeout: 15_000 });
    const currentId = await fallback.getAttribute("data-mastery-question-id");
    expect(currentId).toBeTruthy();
    const cardsAfterMount = await page
      .locator("[data-mastery-question-id]")
      .count();
    await page.waitForTimeout(10_000);
    await expect(fallback).toBeVisible();
    const currentHits = await page
      .locator(`[data-mastery-question-id="${currentId}"]`)
      .count();
    expect(currentHits).toBe(1);
    const cardsLater = await page.locator("[data-mastery-question-id]").count();
    expect(cardsLater).toBe(cardsAfterMount);
  });
});
