import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SideChatEndLine } from "@/features/chat/side-chat/SideChatAnswer";
import {
  savedSideChat,
  SideChatRunner,
  type SideChatState,
} from "@/features/chat/side-chat/SideChatRunner";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { AFTER_ANSWER_MS } from "@/lib/answer-addition";
import type { SessionDetail } from "@/lib/session-api";

type Sent = Record<string, unknown>;

const wire = vi.hoisted(() => ({
  clients: [] as Array<{
    receive: (event: unknown) => void;
    giveUp: () => void;
    sent: Record<string, unknown>[];
    acked: Record<string, unknown>[];
    resumed: [string | null, number] | null;
    open: boolean;
  }>,
  accept: async (_message: Record<string, unknown>): Promise<boolean> => true,
  http: [] as string[],
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    private readonly wire;
    constructor(receive: (event: unknown) => void, giveUp: () => void) {
      this.wire = { receive, giveUp, sent: [], acked: [], resumed: null, open: true } as
        (typeof wire.clients)[number];
      wire.clients.push(this.wire);
    }
    connect() {}
    send(message: Record<string, unknown>) { this.wire.sent.push(message); }
    sendAwaitingAck(message: Record<string, unknown>) {
      this.wire.acked.push(message);
      return wire.accept(message);
    }
    setResumeState(turnId: string | null, seq: number) { this.wire.resumed = [turnId, seq]; }
    disconnect() { this.wire.open = false; }
  },
}));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch: async (path: string) => { wire.http.push(path); return new Response("{}"); },
}));

let seq = 0;
const event = (type: string, over: Partial<StreamEvent> = {}): StreamEvent => ({
  type, source: "chat", stage: "", content: "", metadata: {},
  turn_id: "t1", session_id: "s1", seq: (seq += 1), timestamp: 1, ...over,
} as StreamEvent);
const session = () => event("session", { metadata: { session_id: "s1", turn_id: "t1" } });
const text = (content: string) => event("content", { content });
const done = (status = "completed") => event("done", { metadata: { status } });
const asks = (version: number, id = "q1") => event("tool_result", {
  metadata: { waiting_version: version, tool_metadata: { ask_user: { questions: [{ id, question: "Where?" }] } } },
});

const line = () => wire.clients[wire.clients.length - 1]!;
function sideChat() {
  let state!: SideChatState;
  const sessions: string[] = [];
  const runner = new SideChatRunner({
    onChange: (next) => { state = next; },
    onSession: (id) => sessions.push(id),
  });
  const ask = (content = "Why?") =>
    runner.ask({ type: "start_turn", content, language: "zh" } as never, { role: "user", content });
  return { runner, ask, sessions, get state() { return state; } };
}

beforeEach(() => {
  wire.clients.length = 0;
  wire.http.length = 0;
  wire.accept = async () => true;
  seq = 0;
});
afterEach(() => { cleanup(); vi.useRealTimers(); });

describe("a conversation beside the main chat", () => {
  it("shows an answer and names its conversation once", () => {
    const chat = sideChat();
    expect(chat.ask()).toBe(true);
    expect(line().sent[0]).toMatchObject({ content: "Why?", session_id: null });
    [session(), text("Be"), text("cause.")].forEach((e) => line().receive(e));
    expect(chat.state).toMatchObject({ isStreaming: true, sessionId: "s1", activeTurnId: "t1" });
    line().receive(done());
    expect(chat.state).toMatchObject({ isStreaming: false, activeTurnId: null, end: null });
    expect(chat.state.messages.map((m) => m.content)).toEqual(["Why?", "Because."]);
    expect(chat.sessions).toEqual(["s1"]);
  });

  it("remembers the model of its last question", () => {
    const chat = sideChat();
    const question = { type: "start_turn", content: "Why?" };
    const model = { profile_id: "own", model_id: "b" };
    chat.runner.ask({ ...question, llm_selection: model } as never, { role: "user", content: "Why?" });
    [session(), done()].forEach((e) => line().receive(e));
    expect(chat.state.llmSelection).toEqual(model);
    // A message that names none leaves the server's memory of it as it is.
    chat.ask();
    [session(), done()].forEach((e) => line().receive(e));
    expect(chat.state.llmSelection).toEqual(model);
    chat.runner.ask({ ...question, llm_selection: null } as never, { role: "user", content: "Why?" });
    expect(chat.state.llmSelection).toBeNull();
  });

  it("does not send a second question while an answer is written", () => {
    const chat = sideChat();
    chat.ask();
    line().receive(session());
    expect(chat.ask("And now?")).toBe(false);
    expect(chat.state.messages).toHaveLength(1);
    expect(wire.clients).toHaveLength(1);
  });

  it("takes back text that the server withdraws", () => {
    const chat = sideChat();
    chat.ask();
    [session(), event("content", { content: "draft", metadata: { call_id: "c1", call_kind: "agent_loop_round" } })].forEach((e) => line().receive(e));
    expect(chat.state.messages[1]!.content).toBe("draft");
    line().receive(event("progress", { metadata: { call_id: "c1", trace_kind: "call_status", call_state: "complete", answer_visible: false } }));
    line().receive(event("content", { content: "final", metadata: { call_id: "c2", call_kind: "agent_loop_round" } }));
    line().receive(done());
    expect(chat.state.messages[1]!.content).toBe("final");
  });
});

describe("a finished answer", () => {
  const NOTE = "\n\n> **Correction**: a concentration.";
  const added = () => event("content", { content: NOTE, metadata: { added_to_message: 2 } });
  const answered = () => {
    vi.useFakeTimers();
    const chat = sideChat();
    chat.ask();
    [session(), text("Km is a rate."), event("done", {
      metadata: { status: "completed", user_message_id: 1, assistant_message_id: 2 },
    })].forEach((e) => line().receive(e));
    return chat;
  };

  it("takes in its correction and nothing else", () => {
    const chat = answered();
    [text("stray"), added(), added(), done("failed")].forEach((e) => line().receive(e));
    expect(chat.state).toMatchObject({ isStreaming: false, end: null });
    expect(chat.state.messages.map((m) => m.content)).toEqual(["Why?", "Km is a rate." + NOTE]);
    vi.advanceTimersByTime(AFTER_ANSWER_MS - 1);
    expect(line().open).toBe(true);
    vi.advanceTimersByTime(1);
    expect(line().open).toBe(false);
  });

  it("does not hold up the next question", () => {
    const chat = answered();
    const before = line();
    expect(chat.ask("And now?")).toBe(true);
    expect(before.open).toBe(false);
    before.receive(added());
    vi.advanceTimersByTime(AFTER_ANSWER_MS);
    expect(line().open).toBe(true);
    expect(chat.state.messages.map((m) => m.content)).toEqual(["Why?", "Km is a rate.", "And now?"]);
  });

  it("is let go when its panel closes", () => {
    const chat = answered();
    chat.runner.dispose();
    expect(line().open).toBe(false);
  });
});

describe("Stop", () => {
  it("cancels the running turn and shows that it stopped", () => {
    const chat = sideChat();
    chat.ask();
    [session(), text("Half")].forEach((e) => line().receive(e));
    chat.runner.stop();
    expect(line().acked).toMatchObject([{ type: "cancel_turn", turn_id: "t1" }]);
    expect(wire.http).toEqual(["/api/sessions/s1/cancel"]);
    line().receive(done("cancelled"));
    expect(chat.state).toMatchObject({ isStreaming: false, end: { kind: "stopped" } });
    expect(chat.state.messages[1]!.content).toBe("Half");
    expect(chat.runner.canRetry).toBe(true);
  });

  it("before the first output waits for the turn's name and then cancels it", () => {
    const chat = sideChat();
    chat.ask();
    chat.runner.stop();
    expect(line().acked).toEqual([]);
    line().receive(session());
    line().receive(event("stage_start"));
    expect(line().acked.map((m) => m.turn_id)).toEqual(["t1"]);
  });

  it("gives the box back when the server never confirms it", () => {
    vi.useFakeTimers();
    const chat = sideChat();
    chat.ask();
    line().receive(session());
    chat.runner.stop();
    vi.advanceTimersByTime(8_000);
    expect(chat.state).toMatchObject({ isStreaming: false, end: { kind: "stopped" } });
    expect(line().open).toBe(false);
  });

  it("reads how a turn ended that was over before the Stop arrived", async () => {
    wire.accept = async () => false;
    const chat = sideChat();
    chat.ask();
    line().receive(session());
    chat.runner.stop();
    await Promise.resolve(); await Promise.resolve();
    expect(line().sent.at(-1)).toMatchObject({ type: "resume_from", turn_id: "t1" });
  });
});

describe("an answer that did not complete", () => {
  it("is a failure in the learner's words, with its text kept", () => {
    const chat = sideChat();
    chat.ask();
    [session(), text("Half an ans")].forEach((e) => line().receive(e));
    line().receive(event("error", {
      content: "Turn interrupted by a backend restart",
      metadata: { turn_terminal: true, status: "failed" },
    }));
    expect(chat.state.isStreaming).toBe(true);
    line().receive(done("failed"));
    expect(chat.state.isStreaming).toBe(false);
    expect(chat.state.end).toMatchObject({ kind: "failed", partial: true });
    expect(chat.state.messages[1]!.content).toBe("Half an ans");
    render(<SideChatEndLine end={chat.state.end} language="zh" onRetry={() => {}} />);
    expect(document.body.textContent).toMatch(/[\u4e00-\u9fff]/);
    expect(document.body.textContent).not.toContain("backend restart");
    expect(screen.getByRole("button")).toBeTruthy();
  });

  it("is not called complete when nothing was written", () => {
    const chat = sideChat();
    chat.ask();
    [session(), done()].forEach((e) => line().receive(e));
    expect(chat.state.end).toEqual({ kind: "failed", failure: "incomplete", partial: false, empty: true });
  });

  it("ends a question that the server refused, which never gets DONE", () => {
    const chat = sideChat();
    chat.ask();
    line().receive(event("error", {
      source: "transport", turn_id: undefined, content: "refused",
      metadata: { turn_terminal: true, status: "failed", reason: "start_turn_rejected" },
    }));
    expect(chat.state).toMatchObject({ isStreaming: false, end: { kind: "failed" } });
    expect(chat.state.messages).toHaveLength(1);
  });

  it("is asked again in place of the failed attempt, as a new turn", () => {
    const chat = sideChat();
    chat.ask();
    const first = line().sent[0]!;
    [session(), text("Half"), done("failed")].forEach((e) => line().receive(e));
    chat.runner.retry();
    expect(chat.state.messages.map((m) => m.content)).toEqual(["Why?"]);
    expect(line().sent[0]).toMatchObject({ content: "Why?", session_id: "s1" });
    expect(line().sent[0]!.client_submission_id).not.toBe(first.client_submission_id);
  });

  it("does not leave the question twice in the saved conversation", () => {
    const chat = sideChat();
    const saves = (status: string, user_message_id: number, assistant_message_id?: number) =>
      event("done", { metadata: { status, user_message_id, assistant_message_id } });
    chat.ask();
    [session(), saves("failed", 1)].forEach((e) => line().receive(e));
    chat.runner.retry();
    expect(line().sent[0]).toMatchObject({ content: "Why?", parent_message_id: null });
    [session(), text("Because."), saves("completed", 2, 3)].forEach((e) => line().receive(e));
    chat.ask("And then?");
    expect(line().sent[0]).not.toHaveProperty("parent_message_id");
    [session(), text("Half"), saves("failed", 4, 5)].forEach((e) => line().receive(e));
    chat.runner.retry();
    expect(line().sent[0]).toMatchObject({ content: "And then?", parent_message_id: 3 });

    const row = (id: number, role: string, content: string, parent_message_id: number | null) =>
      ({ id, role, content, parent_message_id, created_at: id });
    expect(savedSideChat("s1", { messages: [
      row(1, "user", "Why?", null), row(2, "user", "Why?", null), row(3, "assistant", "Because.", 2),
      row(4, "user", "And then?", 3), row(5, "assistant", "Half", 4),
      row(6, "user", "And then?", 3), row(7, "assistant", "That.", 6),
    ] } as unknown as SessionDetail).messages.map((m) => m.content))
      .toEqual(["Why?", "Because.", "And then?", "That."]);
  });

  it("keeps the receipt of a question that may have arrived", () => {
    const chat = sideChat();
    chat.ask();
    const first = line().sent[0]!;
    line().giveUp();
    expect(chat.state.end).toMatchObject({ kind: "failed", failure: "unsent" });
    chat.runner.retry();
    expect(line().sent[0]!.client_submission_id).toBe(first.client_submission_id);
    expect(chat.state.messages).toHaveLength(1);
  });
});

describe("a reply to the assistant's question", () => {
  const waiting = () => {
    const chat = sideChat();
    chat.ask();
    [session(), asks(3)].forEach((e) => line().receive(e));
    return chat;
  };

  it("carries only the fields that the server accepts", async () => {
    const chat = waiting();
    const answers = [{ questionId: "q1", text: "Here" }];
    expect(await chat.runner.reply({ answers, waiting_version: 3, waiting_turn_id: "t1" })).toBe(true);
    const { command_id, ...message } = line().acked[0] as Sent;
    expect(command_id).toEqual(expect.any(String));
    expect(message).toEqual({ type: "submit_user_reply", turn_id: "t1", answers, waiting_version: 3 });
  });

  it("binds typed text to the question that waits", async () => {
    const chat = waiting();
    await chat.runner.reply({ text: "Here" });
    expect(line().acked[0]).toMatchObject({ text: "Here", waiting_version: 3 });
  });

  it("is refused for a question that no longer waits", async () => {
    const chat = waiting();
    line().receive(asks(4));
    expect(await chat.runner.reply({ answers: [{ questionId: "q1", text: "Old" }], waiting_version: 3 })).toBe(false);
    expect(line().acked).toEqual([]);
  });

  it("counts once when an unconfirmed reply is sent again", async () => {
    wire.accept = async () => { throw new Error("no answer"); };
    const chat = waiting();
    await expect(chat.runner.reply({ text: "Here" })).rejects.toThrow();
    wire.accept = async () => true;
    await chat.runner.reply({ text: "Here" });
    expect(line().acked[1]!.command_id).toBe(line().acked[0]!.command_id);
  });

  it("does not end the turn when the server refuses it", () => {
    const chat = waiting();
    line().receive(event("error", {
      source: "transport", content: "invalid", metadata: { turn_terminal: true, reason: "invalid_command" },
    }));
    expect(chat.state).toMatchObject({ isStreaming: true, activeTurnId: "t1", end: null });
  });
});

describe("a saved conversation", () => {
  const saved = (over: Partial<SessionDetail> = {}) => savedSideChat("s1", {
    messages: [
      { id: 1, role: "user", content: "Why?", created_at: 1 },
      { id: 2, role: "assistant", content: "Because.", created_at: 2, parent_message_id: 1, trace: { started_at: 1, ended_at: 8 } },
    ],
    ...over,
  } as unknown as SessionDetail);

  it("comes back with the time its answers took", () => {
    const chat = sideChat();
    chat.runner.restore(saved());
    expect(chat.state).toMatchObject({ sessionId: "s1", isStreaming: false });
    expect(chat.state.messages[1]!.trace).toMatchObject({ started_at: 1, ended_at: 8 });
    expect(wire.clients).toHaveLength(0);
  });

  it("goes on with an answer that is still being written", () => {
    const chat = sideChat();
    chat.runner.restore(saved({
      messages: [{ id: 1, role: "user", content: "Why?", created_at: 1 }],
      active_turns: [{ turn_id: "t1" }],
    } as never));
    expect(line().resumed).toEqual(["t1", 0]);
    [text("From the start"), done()].forEach((e) => line().receive(e));
    expect(chat.state.messages.map((m) => m.content)).toEqual(["Why?", "From the start"]);
    expect(chat.state.isStreaming).toBe(false);
  });

  it("does not replace a question that was asked meanwhile", () => {
    const chat = sideChat();
    chat.ask("New");
    chat.runner.restore(saved());
    expect(chat.state.messages.map((m) => m.content)).toEqual(["New"]);
  });
});
