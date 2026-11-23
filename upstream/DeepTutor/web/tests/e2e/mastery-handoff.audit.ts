import { expect, test } from "@playwright/test";

/**
 * Opt-in journey test. It needs a real review session URL because it drives the
 * learner's actual mode switch and waits for the tutor's explanation card.
 *
 *   MASTERY_HANDOFF_URL="http://127.0.0.1:3000/space/learning/..." \
 *   npx playwright test --project=ui-audit tests/e2e/mastery-handoff.audit.ts
 */
test.skip(
  !process.env.MASTERY_HANDOFF_URL,
  "set MASTERY_HANDOFF_URL to a review session with a pending question",
);

test("review to study explains before quizzing", async ({ page }) => {
  await page.goto(process.env.MASTERY_HANDOFF_URL!);

  const pending = page.getByTestId("mastery-pending-banner");
  await expect(pending).toBeVisible({ timeout: 30_000 });

  await page.getByTestId("mastery-mode-study").click();
  await expect(pending).toBeHidden({ timeout: 15_000 });

  await page.getByRole("textbox").fill("继续学习这个知识点，先讲解再出题");
  await page.getByRole("textbox").press("Enter");

  await expect(page.locator("[data-mastery-grade-kind='explain']")).toBeVisible({
    timeout: 60_000,
  });
  await expect(page.getByTestId("mastery-pending-banner")).toBeHidden();
});
