import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ChatMessageList } from "@/features/chat/messages";
import { initI18n } from "@/i18n/init";

initI18n("zh");

const broken = vi.hoisted(() => ({ part: "" }));
const { partThat } = vi.hoisted(() => ({
  partThat: (name: string) =>
    function Part() {
      if (broken.part === name) throw new TypeError("Cannot read properties of undefined");
      return `${name} drawn`;
    },
}));
vi.mock("@/components/quiz/QuizViewer", () => ({ default: partThat("quiz") }));
vi.mock("@/features/chat/trace/TracePresentation", async original => ({
  ...(await original<object>()),
  AssistantActivity: partThat("activity"),
}));
// A list-wide step in front of all messages.
vi.mock("@/lib/message-branches", async original => {
  const real = await original<typeof import("@/lib/message-branches")>();
  return {
    ...real,
    buildVisiblePath: (...args: Parameters<typeof real.buildVisiblePath>) => {
      if (broken.part === "list") throw new TypeError("branches is not iterable");
      return real.buildVisiblePath(...args);
    },
  };
});

const quiz = {
  type: "result", turn_id: "t", session_id: "s", seq: 3, timestamp: 1, stage: "", source: "", content: "",
  metadata: {
    summary: { results: [{ qa_pair: {
      question_id: "q1", question: "哪种酶？", question_type: "choice",
      options: { A: "甲", B: "乙" }, correct_answer: "A", explanation: "",
    } }] },
  },
};
const messages = [
  { id: 1, role: "user" as const, content: "出一道题" },
  { id: 2, role: "assistant" as const, content: "先看这道题。", capability: "deep_question", events: [quiz], parentMessageId: 1 },
  { id: 3, role: "user" as const, content: "下一步呢？", parentMessageId: 2 },
  { id: 4, role: "assistant" as const, content: "读第三章。", parentMessageId: 3 },
];
const show = () =>
  render(
    <ChatMessageList
      messages={messages as never}
      isStreaming={false}
      sessionId="s"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={() => undefined}
    />,
  );

beforeEach(() => {
  broken.part = "";
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});
afterEach(() => vi.restoreAllMocks());

it("shows a line in the place of a card that fails, and the rest of the conversation", async () => {
  broken.part = "quiz";
  show();
  expect(await screen.findByText("这一部分没能显示出来。")).toBeTruthy();
  for (const text of ["出一道题", "先看这道题。", "下一步呢？", "读第三章。"]) {
    expect(await screen.findByText(text)).toBeTruthy();
  }
  expect(document.body.textContent).not.toContain("Cannot read");
});

it("keeps the answer when only the list of steps above it fails", async () => {
  broken.part = "activity";
  show();
  expect(await screen.findByText("读第三章。")).toBeTruthy();
  expect(await screen.findByText("quiz drawn")).toBeTruthy();
  expect(screen.getAllByText("这一部分没能显示出来。")).toHaveLength(2);
});

it("leaves the words of the conversation when the list itself fails", () => {
  broken.part = "list";
  show();
  for (const { content } of messages) expect(screen.getByText(content)).toBeTruthy();
});
