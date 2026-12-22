import { afterEach, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import { calmActionError } from "@/lib/learner-copy";
import { createCategory, renameCategory } from "@/lib/notebook-api";

initI18n("en");

afterEach(() => vi.unstubAllGlobals());

it("says why a tag's name is refused instead of asking to try again", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({ detail: "A category named 'Math' already exists." }, { status: 409 }),
    ),
  );
  for (const attempt of [createCategory("Math"), renameCategory(3, "Math")]) {
    const said = await attempt.catch(error => calmActionError(error));
    expect(said).toBe("There is already a tag with this name.");
  }
});
