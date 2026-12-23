/**
 * A chat beside a conversation starts on the model of that conversation, and
 * keeps its own once it has one (ADR 0048).
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import FollowupChatComposer from "@/components/quiz/FollowupChatComposer";
import type { QuizFollowupTabContext } from "@/context/QuizFollowupContext";
import { savedSideChat } from "@/features/chat/side-chat/SideChatRunner";
import type { SessionDetail } from "@/lib/session-api";

const CONVERSATION = { profile_id: "own", model_id: "of-the-conversation" };
const OWN = { profile_id: "own", model_id: "of-the-side-chat" };
const PICKED = { profile_id: "own", model_id: "picked-here" };

const page = vi.hoisted(() => ({
  conversation: null as unknown,
  thread: {} as Record<string, unknown>,
  sent: vi.fn(() => true),
}));

vi.mock("@/features/chat/ChatStateAdapter", () => ({
  useChatStateAdapter: () => ({ state: { llmSelection: page.conversation } }),
}));
vi.mock("@/context/QuizFollowupContext", () => ({
  useQuizFollowupController: () => ({ sendMessage: page.sent }),
  useFollowupThread: () => ({ messages: [], isStreaming: false, sessionId: null, ...page.thread }),
}));
vi.mock("@/components/chat/home/StandaloneComposer", () => ({
  default: (props: {
    llmSelection: typeof OWN | null;
    onLLMSelectionChange: (value: typeof OWN | null) => void;
    onSubmit: (value: unknown) => void;
  }) => (
    <>
      <output>{props.llmSelection?.model_id ?? "default"}</output>
      <button onClick={() => props.onLLMSelectionChange(PICKED)}>pick</button>
      <button onClick={() => props.onLLMSelectionChange(null)}>default</button>
      <button
        onClick={() =>
          props.onSubmit({ content: "为什么", attachments: [], memoryReferences: [], llmSelection: props.llmSelection })
        }
      >
        send
      </button>
    </>
  ),
}));

const context = {
  questionKey: "q1",
  question: { question_id: "q1", question: "什么是 Km？", question_type: "concept", correct_answer: "", explanation: "" },
  userAnswer: "",
  verdict: "ungraded",
  answerImages: [],
  aiJudgment: "",
  parentQuizSessionId: null,
  notebookEntryId: null,
  followupSessionId: null,
  language: "zh",
  tabLabel: "Q1",
} as unknown as QuizFollowupTabContext;

beforeEach(() => {
  page.conversation = CONVERSATION;
  page.thread = {};
  page.sent.mockClear();
});

it("starts on the model of the conversation it was opened from", () => {
  render(<FollowupChatComposer context={context} />);
  expect(screen.getByRole("status")).toHaveTextContent("of-the-conversation");
  fireEvent.click(screen.getByText("send"));
  expect(page.sent).toHaveBeenCalledWith(expect.objectContaining({ llmSelection: CONVERSATION }));
});

it("keeps the model it used, also the default one", () => {
  page.thread = { sessionId: "s2", llmSelection: OWN };
  const { rerender } = render(<FollowupChatComposer context={context} />);
  expect(screen.getByRole("status")).toHaveTextContent("of-the-side-chat");
  page.thread = { sessionId: "s2", llmSelection: null };
  rerender(<FollowupChatComposer context={{ ...context }} />);
  expect(screen.getByRole("status")).toHaveTextContent("default");
});

it("goes by what the learner picks", () => {
  page.thread = { sessionId: "s2", llmSelection: OWN };
  render(<FollowupChatComposer context={context} />);
  fireEvent.click(screen.getByText("pick"));
  expect(screen.getByRole("status")).toHaveTextContent("picked-here");
  fireEvent.click(screen.getByText("default"));
  expect(screen.getByRole("status")).toHaveTextContent("default");
});

it("is reopened with the model it was saved with", () => {
  const saved = { messages: [], preferences: { llm_selection: OWN } } as unknown as SessionDetail;
  expect(savedSideChat("s2", saved).llmSelection).toEqual(OWN);
  expect(savedSideChat("s2", { messages: [] } as unknown as SessionDetail).llmSelection).toBeNull();
});
