import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

import { ModuleSummaryCard } from "../components/space/learning/ModuleSummaryCard";
import type { ModuleSummary } from "../lib/learning-api";

const DAY = 86_400;

function show(patch: Partial<ModuleSummary>) {
  const summary = {
    module_id: "m0",
    module_name: "Unit 1",
    complete: true,
    mastered_count: 2,
    total_count: 2,
    micro_covered: 0,
    micro_total: 0,
    next_review_at: 0,
    abilities: [],
    retained_risks: [],
    next_module_id: "",
    next_module_name: "",
    next_objectives: [],
    bridge_text: "",
    ...patch,
  } as unknown as ModuleSummary;
  const nothing = () => undefined;
  return render(
    <ModuleSummaryCard summary={summary} onContinue={nothing} onReview={nothing} onDone={nothing} />,
  );
}

describe("ModuleSummaryCard", () => {
  afterEach(cleanup);

  it("does not count drills when there was nothing to drill", () => {
    show({});
    expect(screen.queryByText(/Micro drills/)).toBeNull();
  });

  it("counts the drills that were done", () => {
    show({ micro_covered: 1, micro_total: 2 });
    expect(screen.getByText("Micro drills: 1/2")).toBeTruthy();
  });

  it("calls a review that is due today by that name", () => {
    show({ next_review_at: Date.now() / 1000 - 60 });
    expect(screen.getByText("Next review: Today")).toBeTruthy();
  });

  it("gives the date of a later review", () => {
    const later = Date.now() / 1000 + 5 * DAY;
    show({ next_review_at: later });
    const date = new Date(later * 1000).toLocaleDateString("en");
    expect(screen.getByText(`Next review: ${date}`)).toBeTruthy();
  });
});
