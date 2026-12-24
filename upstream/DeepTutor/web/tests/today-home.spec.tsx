import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import TodayPage from "@/app/(workspace)/today/page";
import { initI18n } from "@/i18n/init";
import * as start from "@/lib/mastery-review-start";
import * as practice from "@/lib/practice-api";
import * as today from "@/lib/today-api";
import { deepsteamRequest } from "@/lib/deepsteam-api";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/today",
}));
vi.mock("@/lib/today-api", async (original) => ({
  ...(await original<typeof today>()),
  getToday: vi.fn(),
}));
vi.mock("@/lib/mastery-review-start", () => ({
  startMasteryReview: vi.fn(() => new Promise(() => undefined)),
  startMasteryStudy: vi.fn(() => new Promise(() => undefined)),
}));
vi.mock("@/lib/practice-api", async (original) => ({
  ...(await original<typeof practice>()),
  getPracticeQuestion: vi.fn(() => new Promise(() => undefined)),
}));
vi.mock("@/lib/deepsteam-api", async (original) => ({
  ...(await original<object>()),
  deepsteamRequest: vi.fn(),
}));
initI18n("en");

const workspace = { content_workspace_id: "ws-848", content_workspace_name: "848 Cell biology" };

function plan(overrides: Partial<today.TodayPlan> = {}): today.TodayPlan {
  return {
    generated_at: 100,
    day_start: 0,
    day_end: 86400,
    timezone: "Asia/Tokyo",
    reviews: [
      {
        kind: "objective",
        path_id: "biochem",
        path_name: "338 Biochemistry",
        objective_id: "km",
        objective_name: "Michaelis constant",
        module_name: "Enzymes",
        due_at: 50,
        forgetting_risk: 0.6,
        mastery: 0.8,
        question_count: 2,
        question_ids: [11, 12],
        ...workspace,
      },
      {
        kind: "questions",
        question_count: 3,
        question_ids: [21, 22, 23],
        due_at: 60,
        forgetting_risk: 0,
        mistakes: 3,
        preview: "Name the rate-limiting enzyme of glycolysis.",
        ...workspace,
      },
    ],
    learn_next: [
      {
        path_id: "biochem",
        path_name: "338 Biochemistry",
        objective_id: "allostery",
        objective_name: "Allosteric regulation",
        module_name: "Enzymes",
        action: "probe",
        mastered: 4,
        total: 9,
        updated_at: 90,
        ...workspace,
      },
    ],
    recent_mistakes: [
      {
        entry_id: 31,
        question: "Why does a mitochondrion need a proton gradient?",
        source: "mastery_path",
        answered_in: "mastery_path",
        material_title: "848 lecture 4",
        result: "partial",
        occurred_at: Date.now() / 1000 - 3600,
        path_id: "cell",
        objective_id: "atp",
        ...workspace,
      },
    ],
    answered_today: 5,
    unavailable_workspaces: [],
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(today.getToday).mockResolvedValue(plan());
  vi.mocked(deepsteamRequest).mockResolvedValue({ model: "mock-large" });
});

it("shows due reviews first, then the next concept and recent mistakes", async () => {
  render(<TodayPage />);
  const reviews = await screen.findByRole("region", { name: "Review first" });
  expect(within(reviews).getByText("Michaelis constant")).toBeInTheDocument();
  expect(within(reviews).getByText(/2 saved wrong questions/)).toBeInTheDocument();
  expect(within(reviews).getByText("3 practice questions are due")).toBeInTheDocument();
  const learn = screen.getByRole("region", { name: "Learn next" });
  expect(within(learn).getByText("Allosteric regulation")).toBeInTheDocument();
  expect(within(learn).getByText(/4 of 9 mastered/)).toBeInTheDocument();
  const mistakes = screen.getByRole("region", { name: "Mistakes from the last 48 hours" });
  expect(within(mistakes).getByText(/Partly right/)).toBeInTheDocument();
  expect(screen.getByText("5 answers saved today")).toBeInTheDocument();
  // Reviews come before learning on the page.
  const order = screen.getAllByRole("region").map((region) => region.getAttribute("aria-labelledby"));
  expect(order).toEqual(["today-reviews", "today-learn", "today-mistakes"]);
});

it("draws the formula in the line of the due questions", async () => {
  const base = plan();
  vi.mocked(today.getToday).mockResolvedValue(
    plan({ reviews: base.reviews.map((item) => (item.kind === "questions" ? { ...item, preview: String.raw`What does $V_{\max}$ mean?` } : item)) }),
  );
  render(<TodayPage />);
  const line = (await screen.findByText("3 practice questions are due")).nextElementSibling as HTMLElement;
  await waitFor(() => expect(line.querySelector(".katex")).not.toBeNull());
  expect(line.textContent).not.toContain("$");
  expect(line).toHaveTextContent(/^What does .* mean\? · /);
});

it("starts one review per press in the workspace that owns the path", async () => {
  render(<TodayPage />);
  const reviews = await screen.findByRole("region", { name: "Review first" });
  const button = within(reviews).getByRole("button", { name: "Start review" });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(start.startMasteryReview).toHaveBeenCalledTimes(1);
  expect(start.startMasteryReview).toHaveBeenCalledWith({
    pathId: "biochem",
    objectiveId: "km",
    objectiveName: "Michaelis constant",
    workspaceId: "ws-848",
  });
  expect(within(screen.getByRole("region", { name: "Learn next" })).getByRole("button", { name: "Continue" })).toBeDisabled();
});

it("continues the next concept of a path", async () => {
  render(<TodayPage />);
  const learn = await screen.findByRole("region", { name: "Learn next" });
  // A classroom lesson made from here counts toward this objective.
  const lesson = new URL(
    within(learn).getByRole("link", { name: "Make a classroom lesson" }).getAttribute("href")!,
    "http://app.local",
  );
  expect(lesson.pathname).toBe("/education");
  expect(Object.fromEntries(lesson.searchParams)).toEqual({
    mastery_path: "biochem",
    objective: "allostery",
    objective_name: "Allosteric regulation",
    objective_workspace: "ws-848",
  });
  fireEvent.click(within(learn).getByRole("button", { name: "Continue" }));
  expect(start.startMasteryStudy).toHaveBeenCalledWith({
    pathId: "biochem",
    objectiveName: "Allosteric regulation",
    workspaceId: "ws-848",
  });
});

it.each([
  ["chapter_test", "Take the chapter test"],
  ["review", "Start review"],
  ["answer_pending", "Answer the open question"],
])("says what a press leads to when it is not the next lesson: %s", async (action, name) => {
  // A course with every objective mastered used to offer only "Continue".
  const base = plan();
  vi.mocked(today.getToday).mockResolvedValue(
    plan({ learn_next: base.learn_next.map((item) => ({ ...item, action, mastered: 9 })) }),
  );
  render(<TodayPage />);
  const learn = await screen.findByRole("region", { name: "Learn next" });
  expect(within(learn).getByRole("button", { name })).toBeEnabled();
});

it("practises saved wrong questions in place and refreshes afterwards", async () => {
  render(<TodayPage />);
  const reviews = await screen.findByRole("region", { name: "Review first" });
  fireEvent.click(within(reviews).getByRole("button", { name: "Redo saved questions" }));
  expect(await screen.findByText("2 remaining")).toBeInTheDocument();
  expect(practice.getPracticeQuestion).toHaveBeenCalledWith(11, "ws-848");
  fireEvent.click(screen.getByRole("button", { name: "Back to Today" }));
  await waitFor(() => expect(today.getToday).toHaveBeenCalledTimes(2));
  expect(await screen.findByRole("region", { name: "Review first" })).toBeInTheDocument();
});

it("tells a learner with nothing due where to start", async () => {
  vi.mocked(today.getToday).mockResolvedValue(
    plan({ reviews: [], learn_next: [], recent_mistakes: [], answered_today: 0 }),
  );
  render(<TodayPage />);
  expect(await screen.findByText("Nothing is due today")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Choose what to learn" })).toBeInTheDocument();
});

it("keeps the last plan on screen when a refresh fails", async () => {
  render(<TodayPage />);
  await screen.findByRole("region", { name: "Review first" });
  vi.mocked(today.getToday).mockRejectedValue(new Error("offline"));
  fireEvent.focus(window);
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be refreshed");
  expect(screen.getByRole("region", { name: "Review first" })).toBeInTheDocument();
});

it("asks a newcomer to connect a model before anything else", async () => {
  vi.mocked(deepsteamRequest).mockResolvedValue({ model: "", error_code: "model_selection_unavailable" });
  vi.mocked(today.getToday).mockResolvedValue(
    plan({ reviews: [], learn_next: [], recent_mistakes: [], answered_today: 0 }),
  );
  render(<TodayPage />);
  const connect = await screen.findByRole("region", { name: "Connect a model first" });
  expect(within(connect).getByRole("link", { name: "Connect model" })).toHaveAttribute("href", "/connect");
  expect(within(connect).getByRole("link", { name: "Look around first" })).toBeInTheDocument();
  expect(screen.queryByText("Nothing is due today")).not.toBeInTheDocument();
});

it.each([
  ["the learning service is still starting", { model: "", error_code: "native_service_unavailable" }],
  ["a model answers", { model: "mock-large" }],
])("does not ask for a model when %s", async (_, connection) => {
  vi.mocked(deepsteamRequest).mockResolvedValue(connection);
  render(<TodayPage />);
  await screen.findByRole("region", { name: "Review first" });
  await waitFor(() => expect(deepsteamRequest).toHaveBeenCalledWith("/models/connection"));
  expect(screen.queryByText("Connect a model first")).not.toBeInTheDocument();
});
