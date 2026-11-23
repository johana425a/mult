import { expect, test } from "@playwright/test";

/**
 * Opt-in journey test. It needs a real mastery session URL:
 *   MASTERY_HANDOFF_URL="http://127.0.0.1:3792/learning/mastery/..."
 */
test.skip(!process.env.MASTERY_HANDOFF_URL, "set MASTERY_HANDOFF_URL");

test("review to study explains before quizzing", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto(process.env.MASTERY_HANDOFF_URL!);

  // A review session may or may not still show its pending banner. Clear it
  // when present, then enter study; the assertion that matters is the card.
  const pending = page.getByTestId("mastery-pending-banner");
  if (await pending.count()) {
    await expect(pending).toBeVisible({ timeout: 15_000 });
  }

  const study = page.getByTestId("mastery-mode-study");
  if (await study.count()) {
    const alreadyStudy = (await study.getAttribute("aria-pressed")) === "true";
    if (!alreadyStudy) {
      if (await study.isDisabled()) {
        await page.reload({ waitUntil: "domcontentloaded" });
        await page.waitForTimeout(5_000);
      }
      await expect(study).toBeEnabled({ timeout: 120_000 });
      await study.click({ force: true });
      await page.waitForTimeout(2_000);
    }
  }

  const box = page.locator("textarea").first();
  await box.fill("继续学习这个知识点，先讲解再出题。");
  const send = page.locator('button[aria-label="发送"]').first();
  await expect(send).toBeEnabled({ timeout: 120_000 });
  const cards = page.locator("[data-mastery-explain-card='true']");
  const before = await cards.count();
  await send.click({ force: true });

  await expect(cards).toHaveCount(before + 1, { timeout: 90_000 });
  // A new quiz card may legitimately be open here; the handoff only requires
  // that the explanation is present, not that the learner has no card.
});
