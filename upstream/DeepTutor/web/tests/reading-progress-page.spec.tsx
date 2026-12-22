import React from "react";
import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import LearningProgressPage from "@/app/(utility)/settings/progress/page";
import { listLearningRecords } from "@/lib/learning-records-api";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("next/link", () => ({ default: ({ children, ...rest }: { children: React.ReactNode; href: string }) => <a {...rest}>{children}</a> }));
vi.mock("@/lib/learning-records-api", () => ({ listLearningRecords: vi.fn() }));
vi.mock("@/lib/reading-workspace-api", () => ({
  listReadingLibraryMaterials: async () => ({ materials: [{ material_id: "m1", title: "细胞讲义" }] }),
}));

const progress = [{ material_id: "m1", latest_locator: 1, latest_percentage: 0.5, furthest_locator: 1, furthest_percentage: 0.5, updated_at: 1 }];

beforeEach(() => vi.mocked(listLearningRecords).mockReset());

it("shows readings only, and the way to what was mastered", async () => {
  // "0 recent learning actions" stood here for a learner with whole courses behind them.
  vi.mocked(listLearningRecords).mockResolvedValue({ progress, activities: [] });
  render(<LearningProgressPage />);
  await screen.findByText("细胞讲义");
  expect(screen.queryByText("Exercises while reading")).toBeNull();
  expect(screen.getByRole("link", { name: "Open Personalized learning" }).getAttribute("href")).toBe("/learning/mastery");
});

it("names an exercise in words, not by its internal ids", async () => {
  vi.mocked(listLearningRecords).mockResolvedValue({
    progress,
    activities: [{ activity_id: "a1", material_id: "m1", extension_id: "guided_learning", action: "guide", locator: 4, result_type: "quiz", created_at: 1 }],
  });
  const { container } = render(<LearningProgressPage />);
  expect((await screen.findAllByText("Exercises while reading")).length).toBe(2);
  expect(container.textContent).toContain("Quiz · ");
  expect(container.textContent).not.toMatch(/guided_learning|guide ·/);
});
