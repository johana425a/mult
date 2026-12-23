import { useEffect } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AskUserOptions, extractMessageSegments } from "@/components/chat/home/AskUserOptions";
import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { QuizFollowupProvider, type QuizFollowupTabContext } from "@/context/QuizFollowupContext";
import { initI18n } from "@/i18n/init";
import type { StreamEvent } from "@/features/chat/model/protocol";

initI18n("en");

// ADR 0049: the app was closed while a question waited for the learner.
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: async () => ({ messages: [
    { id: 1, role: "user", content: "Teach me", created_at: 1 },
    { id: 2, role: "assistant", content: "", created_at: 2, events: [asked("q1"), openEnd] },
  ] }),
}));
vi.mock("@/components/quiz/FollowupChatComposer", async (original) => ({
  ...(await original<typeof import("@/components/quiz/FollowupChatComposer")>()),
  default: () => null,
}));
const { default: QuizFollowupTabBody } = await import("@/components/quiz/QuizFollowupTabBody");

class TestSocket extends EventTarget {
  static last: TestSocket;
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.last = this;
  }
  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }
  receive(data: Record<string, unknown>) {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({
      protocol_version: "2.0", session_id: "s1", timestamp: 1, source: "chat", stage: "", content: "", ...data,
    }) }));
  }
  of(type: string) { return this.sent.filter((message) => message.type === type); }
}

const questions = (...ids: string[]) => ids.map((id) => ({
  id, prompt: `Where to start, ${id}?`, options: [{ label: `Structure ${id}` }, { label: `Transport ${id}` }],
}));
const asked = (...ids: string[]) => ({
  type: "tool_result", metadata: { tool_call_id: "c1", tool_metadata: { ask_user: { questions: questions(...ids) } } },
}) as unknown as StreamEvent;
const openEnd = { type: "done", metadata: { status: "completed", open_question: true } } as unknown as StreamEvent;

function Conversation() {
  const chat = useChatStateAdapter();
  useEffect(() => {
    chat.newSession();
    // Once: the adapter owns the conversation afterwards.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const { messages, isStreaming } = chat.state;
  return (
    <>
      <button onClick={() => chat.sendMessage("Teach me")}>start</button>
      {messages.map((message, index) => message.role === "user"
        ? <p key={index} data-testid="asked">{message.content}</p>
        : extractMessageSegments(message.events, message.content, {
            streaming: isStreaming && index === messages.length - 1, passed: index < messages.length - 1,
          }).map((segment) => segment.kind === "ask_user" &&
            <AskUserOptions key={segment.key} data={segment.data} onSubmit={chat.submitUserReply} />))}
    </>
  );
}

async function questionWaits(...ids: string[]) {
  render(<ChatStateAdapterProvider><Conversation /></ChatStateAdapterProvider>);
  fireEvent.click(screen.getByRole("button", { name: "start" }));
  const socket = TestSocket.last;
  act(() => socket.open());
  await waitFor(() => expect(socket.of("start_turn")).toHaveLength(1));
  act(() => {
    socket.receive({ type: "session", turn_id: "t1", seq: 1 });
    socket.receive({ ...asked(...ids), turn_id: "t1", seq: 2 });
  });
  return socket;
}
const choose = (id = "q1") => fireEvent.click(screen.getByRole("button", { name: new RegExp(`Transport ${id}`) }));
const submit = () => fireEvent.click(screen.getByRole("button", { name: "Submit" }));
const appCameBack = (socket: TestSocket) => act(() => socket.receive({ ...openEnd, turn_id: "t1", seq: 3 }));
const lastQuestion = () => screen.getAllByTestId("asked").at(-1)!.textContent;

beforeEach(() => { vi.stubGlobal("WebSocket", TestSocket); });
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("sends the card's answer as the next message when the turn is over", async () => {
  const socket = await questionWaits("q1");
  appCameBack(socket);
  choose();
  submit();
  await waitFor(() => expect(lastQuestion()).toBe("Transport q1"));
  expect(socket.of("submit_user_reply")).toHaveLength(0);
  // The first card is history now, and does not claim that it was skipped.
  expect(screen.getByText("(see the next message)")).toBeVisible();
  expect(screen.queryByText("(skipped)")).toBeNull();
});

it("keeps an answer that was given while the app was coming back", async () => {
  const socket = await questionWaits("q1");
  choose();
  vi.useFakeTimers();
  submit();
  const reply = socket.of("submit_user_reply")[0];
  act(() => socket.receive({
    type: "command_ack", command_type: "submit_user_reply", command_id: reply.command_id, accepted: false, turn_id: "t1",
  }));
  await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
  expect(lastQuestion()).toBe("Teach me");
  appCameBack(socket);
  await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
  expect(lastQuestion()).toBe("Transport q1");
});

it("does not turn a refused answer into a message while the turn goes on", async () => {
  const socket = await questionWaits("q1");
  choose();
  vi.useFakeTimers();
  submit();
  const reply = socket.of("submit_user_reply")[0];
  act(() => socket.receive({
    type: "command_ack", command_type: "submit_user_reply", command_id: reply.command_id, accepted: false, turn_id: "t1",
  }));
  await act(async () => { await vi.advanceTimersByTimeAsync(8_000); });
  expect(lastQuestion()).toBe("Teach me");
  expect(screen.getByText(/This question is no longer active/)).toBeVisible();
});

it("names each question when several were asked, and says so when all are skipped", async () => {
  appCameBack(await questionWaits("q1", "q2"));
  choose("q1");
  if (!screen.queryByRole("button", { name: /Transport q2/ })) fireEvent.click(screen.getByRole("button", { name: /Next/ }));
  choose("q2");
  fireEvent.click(screen.getByRole("button", { name: /Submit/ }));
  await waitFor(() => expect(lastQuestion()).toBe(
    "Where to start, q1?\nTransport q1\n\nWhere to start, q2?\nTransport q2"));
  cleanup();
  appCameBack(await questionWaits("q1"));
  fireEvent.click(screen.getByRole("button", { name: /Skip/ }));
  await waitFor(() => expect(lastQuestion()).toBe("Skip this question and go on."));
});

it("answers the restored question of a quiz follow-up with what the composer would send along", async () => {
  const context = {
    questionKey: "k", question: { question_id: "1", question: "Why?", question_type: "short" }, userAnswer: "Because",
    isCorrect: false, answerImages: [], aiJudgment: "", parentQuizSessionId: null, notebookEntryId: null,
    followupSessionId: "s1", language: "en", tabLabel: "Q1",
  } as unknown as QuizFollowupTabContext;
  render(<QuizFollowupProvider><QuizFollowupTabBody context={context} /></QuizFollowupProvider>);
  await screen.findByText("Transport q1");
  choose();
  submit();
  act(() => TestSocket.last.open());
  await waitFor(() => expect(TestSocket.last.of("start_turn")).toHaveLength(1));
  const [message] = TestSocket.last.of("start_turn");
  expect(message).toMatchObject({ content: "Transport q1", session_id: "s1", language: "en" });
  expect(message.followup_question_context).toBeTruthy();
  // Absent, so that the conversation keeps its model.
  expect(message).not.toHaveProperty("llm_selection");
});

it("shows a question once when the restarted agent asked it again", () => {
  const resolved = (metadata: object) => ({
    type: "progress", metadata: { ask_user_resolved: true, ask_user_tool_call_id: "c1", ...metadata },
  }) as unknown as StreamEvent;
  const again = asked("q1");
  again.metadata = { ...again.metadata, tool_call_id: "c2" };
  const cards = (close: StreamEvent, next = again) =>
    extractMessageSegments([asked("q1"), close, next], "", { streaming: true })
      .filter((segment) => segment.kind === "ask_user").length;
  expect(cards(resolved({}))).toBe(1);
  // What the learner skipped, or another question, stays in the record.
  expect(cards(resolved({ answers: [], reply_preview: "(skipped)" }))).toBe(2);
  const other = asked("q2");
  other.metadata = { ...other.metadata, tool_call_id: "c2" };
  expect(cards(resolved({}), other)).toBe(2);
});
