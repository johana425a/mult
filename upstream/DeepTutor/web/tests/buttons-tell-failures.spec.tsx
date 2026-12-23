import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { MasteryQuestionCard } from "@/components/chat/home/MasteryQuestionCard";
import OrganizedSessionList from "@/components/courses/OrganizedSessionList";
import MyAgentsSection from "@/components/space/MyAgentsSection";
import { PathTitle } from "@/components/space/learning/PathTitle";
import { VoicePlaybackPrefs } from "@/features/settings/sections/models/VoicePlaybackPrefs";
import { initI18n } from "@/i18n/init";
import type { MasteryQuestion } from "@/lib/mastery-question";
import type { SessionSummary } from "@/lib/session-api";

initI18n("en");

const mocks = vi.hoisted(() => ({
  notify: vi.fn(),
  fetch: vi.fn(),
  deleteSession: vi.fn(),
  deleteAgent: vi.fn(),
  saveAgent: vi.fn(),
}));
vi.mock("@/lib/notifications", () => ({ notify: mocks.notify }));
vi.mock("@/lib/ask-confirm", () => ({ askConfirm: async () => true }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/space" }));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({ activeSessionId: null, setActiveSessionId: vi.fn() }),
}));
vi.mock("@/lib/imports-api", () => ({
  importChatHistory: vi.fn(),
  listImportedSessions: async () => [imported("s1"), imported("s2")],
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<object>()),
  deleteSession: mocks.deleteSession,
}));
vi.mock("@/lib/chat-import/agent-store", async (original) => ({
  ...(await original<object>()),
  getAgents: async () => [
    { id: "ag", name: "Notes", source: "codex", scope: { kind: "all" }, handle: null, createdAt: 1, lastSyncAt: 1 },
  ],
  saveAgent: mocks.saveAgent,
  deleteAgent: mocks.deleteAgent,
}));

const imported = (id: string) =>
  ({
    id, session_id: id, title: `Chat ${id}`, created_at: 1, updated_at: 1, message_count: 2, last_message: "",
    preferences: { import: { source: "codex", agent_id: "ag", source_cwd: "/notes" } },
  }) as unknown as SessionSummary;
const offline = () => Promise.reject(new TypeError("Failed to fetch"));

/** One line for the learner, and not the browser's own words. */
async function toldOnce() {
  await waitFor(() => expect(mocks.notify).toHaveBeenCalledOnce());
  const [text, options] = mocks.notify.mock.calls[0];
  expect(text).toMatch(/\S/);
  expect(text).not.toMatch(/fetch|Request failed/i);
  expect(options).toEqual({ tone: "error" });
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal("fetch", mocks.fetch);
});

it.each(["Pin", "Archive", "Biochemistry"])("a conversation whose menu says %s", async (choice) => {
  render(
    <OrganizedSessionList
      sessions={[imported("s1")]}
      courses={[{ id: "c1", name: "Biochemistry", color: "#333" } as never]}
      activeSessionId={null}
      onSelect={vi.fn()}
      onRename={vi.fn()}
      onDelete={vi.fn()}
      onOrganize={offline}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Conversation actions" }));
  fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: choice }));
  await toldOnce();
  expect(screen.queryByRole("menu")).toBeNull();
});

it("a term whose spelling could not be settled stays, and one that was leaves the others", async () => {
  const question = {
    questionId: "q", prompt: "Name the enzyme.", questionType: "short", objectiveName: "", difficulty: "medium",
    attempt: 1, options: [], allowFreeText: true, leadIn: "", leadInVersion: 0, teachingText: "", sourceFooter: "",
    glossaryScope: "kb",
    glossaryWarnings: [{ term: "hexokinose", canonical: "hexokinase" }, { term: "adenylote", canonical: "adenylate" }],
  } as unknown as MasteryQuestion;
  render(<MasteryQuestionCard question={question} grade={null} answered={false} submittedAnswer="" onSubmit={() => true} />);
  mocks.fetch.mockResolvedValueOnce(new Response("{}", { status: 500 }));
  fireEvent.click(screen.getByRole("button", { name: "Use hexokinase" }));
  await toldOnce();
  expect(screen.getByText("hexokinose")).toBeInTheDocument();

  mocks.fetch.mockResolvedValueOnce(new Response("{}", { status: 200 }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Use hexokinase" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Use hexokinase" }));
  await waitFor(() => expect(screen.queryByText("hexokinose")).toBeNull());
  expect(screen.getByText("adenylote")).toBeInTheDocument();
  expect(mocks.notify).toHaveBeenCalledOnce();
});

it("a goal that could not be renamed keeps the field and what was typed", async () => {
  render(<PathTitle displayName="Enzymes" storedName="Enzymes" onRename={offline} />);
  fireEvent.click(screen.getByRole("button", { name: "Rename" }));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Enzyme kinetics" } });
  fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
  await toldOnce();
  await waitFor(() => expect(screen.getByRole("textbox")).toBeEnabled());
  expect(screen.getByRole("textbox")).toHaveValue("Enzyme kinetics");
});

it("imported conversations that cannot all be deleted keep their card", async () => {
  render(<MyAgentsSection />);
  const chooseDelete = async () => {
    fireEvent.click(await screen.findByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete agent" }));
  };
  mocks.deleteSession.mockResolvedValueOnce(undefined).mockImplementationOnce(offline);
  await chooseDelete();
  await toldOnce();
  expect(mocks.deleteAgent).not.toHaveBeenCalled();
  expect(await screen.findByText("Notes")).toBeInTheDocument();

  mocks.deleteSession.mockResolvedValue(undefined);
  await chooseDelete();
  await waitFor(() => expect(mocks.deleteAgent).toHaveBeenCalledWith("ag"));
  expect(mocks.notify).toHaveBeenCalledOnce();
});

it("a reading switch that was not saved goes back", async () => {
  mocks.fetch.mockImplementation(async () => new Response(JSON.stringify({ ui: { voice_autoplay: false, voice_math_speak: true } })));
  render(<VoicePlaybackPrefs />);
  const [autoplay] = screen.getAllByRole("switch");
  await waitFor(() => expect(autoplay).toBeEnabled());
  mocks.fetch.mockImplementation(async () => new Response("{}", { status: 503 }));
  fireEvent.click(autoplay);
  expect(autoplay).toBeChecked();
  await toldOnce();
  expect(autoplay).not.toBeChecked();
});
