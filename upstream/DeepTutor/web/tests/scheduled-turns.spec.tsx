import { useEffect } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import TaskBoardRuntime from "@/components/tasks/TaskBoardRuntime";
import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { DEFAULT_TASK_COLORS } from "@/lib/task-board-api";
import { subscribeNotifications } from "@/lib/notifications";
import { subscribeSessionChanges } from "@/lib/session-events";

initI18n("zh");

// A due task starts a turn on its own (ADR 0041). The real account stream and
// the real chat adapter, over a scripted event stream, socket and transcript.
class TestStream extends EventTarget {
  static instances: TestStream[] = [];
  onmessage?: (event: MessageEvent) => void;
  closed = false;

  constructor() {
    super();
    TestStream.instances.push(this);
  }

  close() {
    this.closed = true;
  }

  started(turn: Record<string, unknown>) {
    this.dispatchEvent(new MessageEvent("scheduled-turn", {
      data: JSON.stringify({
        workspace_id: "", session_id: "chat", name: "复习", title: "细胞膜",
        started_at: performance.timeOrigin + 60_000, ...turn,
      }),
    }));
  }
}

class TestSocket extends EventTarget {
  static instances: TestSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];

  constructor() {
    super();
    TestSocket.instances.push(this);
  }

  open() {
    this.readyState = 1;
    this.dispatchEvent(new Event("open"));
  }

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.readyState = 3;
    this.dispatchEvent(new Event("close"));
  }

  frame(turnId: string, seq: number, type: string, content = "", metadata = {}) {
    this.dispatchEvent(new MessageEvent("message", {
      data: JSON.stringify({
        protocol_version: "2.0", type, turn_id: turnId, session_id: "chat",
        seq, timestamp: Date.now() / 1000, metadata, content,
      }),
    }));
  }
}

const row = (id: number, role: string, content: string, parent: number | null) => ({
  id, session_id: "chat", role, content, events: [], attachments: [],
  created_at: id, parent_message_id: parent,
});

let transcript: Record<string, unknown>;
let notices: string[];
let stop: () => void;

function Conversation() {
  const chat = useChatStateAdapter();
  const { loadSession } = chat;
  useEffect(() => {
    void loadSession("chat");
  }, [loadSession]);
  return (
    <>
      {chat.state.messages.map((message, index) => <p key={index}>{message.content}</p>)}
      <span data-testid="streaming">{String(chat.state.isStreaming)}</span>
    </>
  );
}

beforeEach(() => {
  window.history.replaceState({}, "", "/chat/chat");
  transcript = {
    id: "chat", session_id: "chat", title: "细胞膜", status: "idle", preferences: {}, active_turns: [],
    messages: [row(1, "user", "一分钟后提醒我", null), row(2, "assistant", "好的", 1)],
  };
  vi.stubGlobal("EventSource", TestStream);
  vi.stubGlobal("WebSocket", TestSocket);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input instanceof Request ? input.url : input);
    if (url.includes("task-board")) {
      return Response.json({ cards: [], colors: DEFAULT_TASK_COLORS, session_links: [], revision: 0 });
    }
    return Response.json(/\/api\/sessions\/chat(\?|$)/.test(url) ? transcript : {});
  }));
  notices = [];
  stop = subscribeNotifications((notice) => notices.push(notice.message));
});

afterEach(() => {
  stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  TestStream.instances = [];
  TestSocket.instances = [];
  window.history.replaceState({}, "", "/");
});

const page = () => render(
  <TaskBoardRuntime>
    <ChatStateAdapterProvider><Conversation /></ChatStateAdapterProvider>
  </TaskBoardRuntime>,
);

it("shows a due task in the open conversation while its answer is written", async () => {
  page();
  await screen.findByText("好的");
  transcript = {
    ...transcript, status: "running", active_turns: [{ turn_id: "due", status: "running" }],
    messages: [...transcript.messages as unknown[], row(3, "user", "定时任务到时间了", 2)],
  };
  act(() => TestStream.instances[0].started({ turn_id: "due" }));
  await screen.findByText("定时任务到时间了");
  const socket = await waitFor(() => {
    const last = TestSocket.instances.at(-1);
    expect(last).toBeDefined();
    return last!;
  });
  act(() => socket.open());
  await waitFor(() => expect(socket.sent).toContainEqual(
    expect.objectContaining({ type: "resume_from", turn_id: "due" }),
  ));
  act(() => {
    socket.frame("due", 1, "session");
    socket.frame("due", 2, "content", "该复习了");
  });
  await screen.findByText("该复习了");
  expect(notices).toEqual([]);
});

it("tells a learner who is elsewhere, once, and refreshes the list", async () => {
  page();
  await screen.findByText("好的");
  window.history.replaceState({}, "", "/settings");
  const listed = vi.fn();
  const unsubscribe = subscribeSessionChanges(listed);
  act(() => {
    TestStream.instances[0].started({ turn_id: "elsewhere" });
    TestStream.instances[0].started({ turn_id: "elsewhere" });
    // From before this page was opened: a new connection repeats recent turns.
    TestStream.instances[0].started({ turn_id: "old", started_at: performance.timeOrigin - 1 });
  });
  unsubscribe();
  act(() => TestStream.instances[0].started({ turn_id: "held", waiting: true, title: "New conversation" }));
  expect(notices).toEqual([
    "定时任务“复习”已经在对话“细胞膜”里开始了。",
    "定时任务“复习”到时间了。等你回答完对话“新对话”里的问题，它就会开始。",
  ]);
  expect(listed).toHaveBeenCalledTimes(1);
});

it("keeps the line for a learner who is not looking, and lets the desktop tell them", async () => {
  const learnerNotice = vi.fn(async () => true);
  vi.stubGlobal("deepsteamDesktop", { learnerNotice });
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const look = (value: boolean) => act(() => {
    hidden.mockReturnValue(!value);
    document.dispatchEvent(new Event("visibilitychange"));
  });
  try {
    page();
    await screen.findByText("好的");
    window.history.replaceState({}, "", "/settings");
    act(() => TestStream.instances[0].started({ turn_id: "away" }));
    const line = "定时任务“复习”已经在对话“细胞膜”里开始了。";
    expect(learnerNotice).toHaveBeenCalledExactlyOnceWith({ title: "DeepSteam", text: line });
    expect(notices).toEqual([]);
    look(false);
    expect(notices).toEqual([]);
    look(true);
    look(false);
    look(true);
    expect(notices).toEqual([line]);

    // The desktop also speaks for the open conversation, which on return shows
    // the question itself.
    look(false);
    window.history.replaceState({}, "", "/chat/chat");
    act(() => TestStream.instances[0].started({ turn_id: "open" }));
    expect(learnerNotice).toHaveBeenCalledTimes(2);
    look(true);
    expect(notices).toEqual([line]);
  } finally {
    hidden.mockRestore();
  }
});

it("connects again when the stream falls silent, which no error announces", async () => {
  vi.useFakeTimers();
  await act(async () => void render(<TaskBoardRuntime>{null}</TaskBoardRuntime>));
  const [first] = TestStream.instances;
  for (let i = 0; i < 6; i += 1) {
    act(() => void first.dispatchEvent(new MessageEvent("alive", { data: "1" })));
    act(() => void vi.advanceTimersByTime(5000));
  }
  expect(TestStream.instances).toHaveLength(1);
  await act(async () => void vi.advanceTimersByTime(25_000));
  expect(first.closed).toBe(true);
  expect(TestStream.instances.length).toBeGreaterThan(1);
  expect(TestStream.instances.at(-1)!.closed).toBe(false);
});

it("gives the connection back when the page is left, and asks again on the way back", async () => {
  page();
  await screen.findByText("好的");
  const turned = (type: string, persisted: boolean) =>
    act(() => void window.dispatchEvent(Object.assign(new Event(type), { persisted })));
  // The first time a page is shown it has its stream already.
  turned("pageshow", false);
  expect(TestStream.instances).toHaveLength(1);
  turned("pagehide", true);
  expect(TestStream.instances[0].closed).toBe(true);
  turned("pageshow", true);
  expect(TestStream.instances).toHaveLength(2);
  expect(TestStream.instances[1].closed).toBe(false);
});
