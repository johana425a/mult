import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import CourseDetailPage from "@/app/(utility)/courses/[courseId]/page";
import { initI18n } from "@/i18n/init";
import type { CourseState, StudyCourse } from "@/lib/courses-api";

initI18n("en");

const api = vi.hoisted(() => ({
  listCourses: vi.fn(),
  getCourseState: vi.fn(),
  setSyllabusUnitCovered: vi.fn(),
  updateCourse: vi.fn(),
  detachCourseResource: vi.fn(),
  listAllSessions: vi.fn(),
  updateSessionOrganization: vi.fn(),
  notify: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ courseId: "c1" }),
}));
vi.mock("@/lib/notifications", () => ({ notify: api.notify }));
vi.mock("@/lib/courses-api", async (original) => ({
  ...(await original<object>()),
  listCourses: api.listCourses,
  getCourseState: api.getCourseState,
  setSyllabusUnitCovered: api.setSyllabusUnitCovered,
  updateCourse: api.updateCourse,
  detachCourseResource: api.detachCourseResource,
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<object>()),
  listAllSessions: api.listAllSessions,
  updateSessionOrganization: api.updateSessionOrganization,
}));

const unit = (id: string, position: number, covered: boolean) => ({ id, position, title: `Unit ${id}`, topics: [], covered });
const course = (patch: Partial<StudyCourse> = {}): StudyCourse => ({
  id: "c1", name: "Biochemistry", description: "", color: "#C65D2E", created_at: 1, updated_at: 1,
  instructions: "", agent_notes: "", default_capability: "", default_persona: "",
  resources: [], syllabus: [unit("a", 0, false), unit("b", 1, false)], status: "active", archived_at: 0, ...patch,
});
/** The picture of the course that the server puts together, with these units done. */
const picture = (...covered: string[]): CourseState => ({
  course: course(),
  resources: [],
  sessions: { active: 0, archived: 0, recent: [] },
  mastery: { paths: [] },
  question_bank: { total: 0, wrong: 0, weak_categories: [] },
  reading: { workspaces: [] },
  syllabus: {
    total: 2,
    covered: covered.length,
    next: null,
    units: ["a", "b"].map((id, position) => ({ ...unit(id, position, covered.includes(id)), wrong_questions: 0 })),
  },
});
const offline = () => Promise.reject(new TypeError("Failed to fetch"));
const box = (name: string) => screen.getByRole("checkbox", { name: new RegExp(name) });
const conventions = () => screen.getByPlaceholderText(/Use C for examples/);

beforeEach(() => {
  vi.resetAllMocks();
  api.listCourses.mockResolvedValue([course()]);
  api.getCourseState.mockResolvedValue(picture());
  api.listAllSessions.mockResolvedValue([]);
});

it("stays where it is while a unit is ticked, and shows the tick at once", async () => {
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  const words = conventions();
  fireEvent.change(words, { target: { value: "Always give the enzyme class" } });

  let saved = () => {};
  api.setSyllabusUnitCovered.mockReturnValue(new Promise<void>((done) => { saved = done; }));
  fireEvent.click(box("Unit a"));
  expect(box("Unit a")).toBeChecked();

  let arrive = (_state: CourseState) => {};
  api.getCourseState.mockReturnValue(new Promise((done) => { arrive = done; }));
  await act(async () => saved());
  await waitFor(() => expect(api.getCourseState).toHaveBeenCalledTimes(2));
  // The course is being read again: nothing of the page has gone meanwhile.
  expect(conventions()).toBe(words);
  expect(words).toHaveValue("Always give the enzyme class");
  expect(box("Unit a")).toBeChecked();
  await act(async () => arrive(picture("a")));
  expect(screen.getByText("1 of 2 units covered")).toBeInTheDocument();
  expect(conventions()).toHaveValue("Always give the enzyme class");
  expect(api.notify).not.toHaveBeenCalled();
});

it("takes a tick back that was not saved, and says so", async () => {
  api.setSyllabusUnitCovered.mockImplementation(offline);
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  fireEvent.click(box("Unit b"));
  await waitFor(() => expect(box("Unit b")).not.toBeChecked());
  expect(api.notify).toHaveBeenCalledOnce();
  expect(api.notify.mock.calls[0][0]).not.toMatch(/fetch/i);
});

it("does not show what was read before the last change", async () => {
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  let arrive = (_state: CourseState) => {};
  api.setSyllabusUnitCovered.mockResolvedValue(undefined);
  api.getCourseState.mockReturnValueOnce(new Promise((done) => { arrive = done; }));
  fireEvent.click(box("Unit a"));
  await waitFor(() => expect(api.getCourseState).toHaveBeenCalledTimes(2));
  // The second tick is saved while the course is still being read after the first.
  api.getCourseState.mockResolvedValue(picture("a", "b"));
  fireEvent.click(box("Unit b"));
  await screen.findByText("2 of 2 units covered");
  await act(async () => arrive(picture("a")));
  expect(screen.getByText("2 of 2 units covered")).toBeInTheDocument();
  expect(box("Unit b")).toBeChecked();
});

it("keeps words that were typed while the ones before them were being saved", async () => {
  let saved = (_course: StudyCourse) => {};
  api.updateCourse.mockReturnValueOnce(new Promise((done) => { saved = done; }));
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  fireEvent.change(conventions(), { target: { value: "Short answers" } });
  fireEvent.blur(conventions());
  fireEvent.change(conventions(), { target: { value: "Short answers, with units" } });
  await act(async () => saved(course({ instructions: "Short answers" })));
  expect(conventions()).toHaveValue("Short answers, with units");
  expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();

  api.updateCourse.mockImplementationOnce(offline);
  fireEvent.blur(conventions());
  await waitFor(() => expect(api.notify).toHaveBeenCalledOnce());
  expect(conventions()).toHaveValue("Short answers, with units");
});

it("says that the course could not be read, which is not a course that is gone", async () => {
  api.listCourses.mockImplementationOnce(offline);
  render(<CourseDetailPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("heading", { name: "Biochemistry" })).toBeInTheDocument();
  expect(screen.queryByText("Course not found")).toBeNull();
});

it("shows the saved outline when only the picture around it cannot be read", async () => {
  api.getCourseState.mockImplementation(offline);
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  expect(screen.getByText("0 of 2 units covered")).toBeInTheDocument();
  expect(box("Unit a")).toBeInTheDocument();
});

it("keeps a name that is being typed when the course is read again behind the form", async () => {
  let saved = () => {};
  api.setSyllabusUnitCovered.mockReturnValue(new Promise<void>((done) => { saved = done; }));
  render(<CourseDetailPage />);
  await screen.findByRole("heading", { name: "Biochemistry" });
  fireEvent.click(box("Unit a"));
  fireEvent.click(screen.getByRole("button", { name: "Course actions" }));
  fireEvent.click(screen.getByRole("button", { name: "Edit course" }));
  fireEvent.change(screen.getByLabelText("Course name"), { target: { value: "Biochemistry II" } });
  api.listCourses.mockResolvedValue([course({ updated_at: 2 })]);
  await act(async () => saved());
  await waitFor(() => expect(api.listCourses).toHaveBeenCalledTimes(2));
  expect(screen.getByLabelText("Course name")).toHaveValue("Biochemistry II");
});
