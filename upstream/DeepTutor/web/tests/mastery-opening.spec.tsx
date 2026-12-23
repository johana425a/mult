import { StrictMode, useCallback } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { useMasteryStudySession } from "@/hooks/useMasteryStudySession";
import { useMasteryOpening } from "@/hooks/useMasteryOpening";
import { isMasteryDraftSendReady } from "@/lib/mastery-study-route";
import { setPendingPrompt } from "@/lib/pending-prompt";
import { MASTERY_OPENING_SCOPE, masteryNextStepScope } from "@/lib/mastery-mode";
import { initI18n } from "@/i18n/init";

initI18n("en");
const mocks = vi.hoisted(() => ({
  refresh: vi.fn(),
  revision: 0,
  topic: vi.fn(),
  sessions: vi.fn(),
  getSession: vi.fn(),
  replace: vi.fn(),
  requests: [] as Record<string, unknown>[],
  emit: undefined as
    undefined | ((event: Record<string, unknown>) => void),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => router,
  useSearchParams: () => searchParams,
}));
const searchParams = new URLSearchParams();
const router = { replace: mocks.replace };
vi.mock("@/lib/learning-api", () => ({
  fetchMasteryTopic: mocks.topic,
  fetchMasteryTopicSessions: mocks.sessions,
}));
vi.mock("@/lib/session-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-api")>()),
  getSession: mocks.getSession,
}));
vi.mock("@/hooks/useMasteryPathActivity", () => ({
  useMasteryPathActivity: () => ({
    revision: mocks.revision,
    refresh: mocks.refresh,
  }),
}));
vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    constructor(emit: typeof mocks.emit) {
      mocks.emit = emit;
    }
    connect() {}
    disconnect() {}
    setResumeState() {}
    // Connection-state hooks of the real client (chat controls in source).
    onConnectionState(): () => void {
      return () => undefined;
    }
    get cursorTurnId(): string | null {
      return null;
    }
    rewritePending(): void {}
    send(message: Record<string, unknown>) {
      mocks.requests.push(message);
    }
    sendAwaitingAck(message: Record<string, unknown>) {
      mocks.requests.push(message);
      return Promise.resolve(true);
    }
  },
}));
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const topic = (pathId: string) => ({
  path_id: pathId,
  sources: [],
  map: {
    modules: [],
    counts: { mastered: 0, learning: 0, new: 0, total: 0 },
  },
});
function Harness({
  pathId,
  sessionId,
}: {
  pathId: string;
  sessionId?: string;
}) {
  const { state, sendMessage } = useChatStateAdapter();
  const session = useMasteryStudySession(
    pathId,
    sessionId,
    "",
    "outline",
  );
  const submit = useCallback(
    (content: string) => {
      if (
        session.sessionLoading ||
        session.sessionError ||
        state.isStreaming
      )
        return false;
      sendMessage(content);
      return true;
    },
    [
      sendMessage,
      session.sessionLoading,
      session.sessionError,
      state.isStreaming,
    ],
  );
  useMasteryOpening({
    pathId,
    topicReady: Boolean(session.topic),
    hasMessages: state.messages.length > 0,
    sessionLoading: session.sessionLoading,
    sessionError: session.sessionError,
    sessionMode: session.sessionMode,
    openingMode: sessionId ? null : "outline",
    isStreaming: state.isStreaming,
    submit,
  });
  return (
    <>
      <span data-testid="loading">
        {String(session.sessionLoading)}
      </span>
      <span data-testid="error">{session.sessionError}</span>
      <span data-testid="server-id">{state.sessionId ?? "none"}</span>
      <span data-testid="mastered">{session.topic?.map.counts.mastered}</span>
      <button type="button" onClick={() => submit("Change the course")}>ask</button>
    </>
  );
}
const view = (pathId: string, sessionId?: string) => (
  <StrictMode>
    <ChatStateAdapterProvider>
      <Harness pathId={pathId} sessionId={sessionId} />
    </ChatStateAdapterProvider>
  </StrictMode>
);
const starts = () =>
  mocks.requests.filter((r) => r.type === "start_turn");
beforeEach(() => {
  mocks.revision = 0;
  mocks.requests.length = 0;
  mocks.emit = undefined;
  mocks.topic.mockReset();
  mocks.sessions.mockReset();
  mocks.getSession.mockReset();
  mocks.replace.mockClear();
});

describe("mastery opening binding", () => {
  it("waits for an empty topic's draft and sends exactly once with its path", async () => {
    const pending = deferred<ReturnType<typeof topic>>();
    mocks.topic.mockReturnValue(pending.promise);
    setPendingPrompt("Design my outline", MASTERY_OPENING_SCOPE);
    render(view("topic_created"));
    expect(starts()).toHaveLength(0);
    expect(screen.getByTestId("loading")).toHaveTextContent("true");
    await act(async () => pending.resolve(topic("topic_created")));
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0]).toMatchObject({
      workspace_mode: "mastery_path",
      mastery_path_id: "topic_created",
      mastery_session_mode: "outline",
      content: "Design my outline",
    });
    expect(screen.getByTestId("server-id")).toHaveTextContent("none");
    await act(async () =>
      mocks.emit?.({
        type: "session",
        metadata: { session_id: "unified_bound" },
      }),
    );
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith(
        "/learning/mastery/topic_created/sessions/unified_bound",
        {
          scroll: false,
        },
      ),
    );
    expect(starts()).toHaveLength(1);
  });

  it("ignores a delayed topic after switching paths", async () => {
    const old = deferred<ReturnType<typeof topic>>();
    const next = deferred<ReturnType<typeof topic>>();
    mocks.topic.mockImplementation((id: string) =>
      id === "topic_old" ? old.promise : next.promise,
    );
    const rendered = render(view("topic_old"));
    rendered.rerender(view("topic_next"));
    await act(async () => old.resolve(topic("topic_old")));
    expect(starts()).toHaveLength(0);
    await act(async () => next.resolve(topic("topic_next")));
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0]).toMatchObject({
      mastery_path_id: "topic_next",
    });
  });

  it("does not send when existing-session membership fails", async () => {
    mocks.topic.mockResolvedValue(topic("topic_created"));
    mocks.sessions.mockResolvedValue([]);
    render(view("topic_created", "other_session"));
    await waitFor(() =>
      expect(screen.getByTestId("error").textContent).toContain(
        "different goal",
      ),
    );
    expect(starts()).toHaveLength(0);
  });

  it("blocks opening while an existing session loads and after failure", async () => {
    const pending = deferred<never>();
    mocks.topic.mockResolvedValue(topic("topic_created"));
    mocks.sessions.mockResolvedValue([{ session_id: "session_saved" }]);
    mocks.getSession.mockReturnValue(pending.promise);
    render(view("topic_created", "session_saved"));
    await waitFor(() => expect(mocks.getSession).toHaveBeenCalled());
    expect(starts()).toHaveLength(0);
    await act(async () =>
      pending.reject(new Error("Session unavailable")),
    );
    await waitFor(() =>
      expect(screen.getByTestId("error")).toHaveTextContent(
        /didn't open just now|没打开/,
      ),
    );
    expect(starts()).toHaveLength(0);
  });

  it("preserves an existing session's stored study mode", async () => {
    mocks.topic.mockResolvedValue(topic("topic_created"));
    mocks.sessions.mockResolvedValue([{ session_id: "session_saved" }]);
    mocks.getSession.mockResolvedValue({
      session_id: "session_saved",
      messages: [],
      preferences: {
        workspace_mode: "mastery_path",
        mastery_path_id: "topic_created",
        mastery_session_mode: "study",
      },
    });
    render(view("topic_created", "session_saved"));
    await waitFor(() =>
      expect(screen.getByTestId("loading")).toHaveTextContent("false"),
    );
    expect(screen.getByTestId("server-id")).toHaveTextContent(
      "session_saved",
    );
    expect(starts()).toHaveLength(0);
  });

  it.each([
    ["another course", "topic_other", "/learning/mastery/topic_other/sessions/session_saved?dt_workspace="],
    ["no course", "session_saved", "/chat/session_saved?dt_workspace="],
  ])("follows a conversation that the tutor moved to %s", async (_label, movedTo, page) => {
    mocks.topic.mockResolvedValue(topic("topic_created"));
    mocks.sessions.mockResolvedValue([{ session_id: "session_saved" }]);
    mocks.getSession.mockResolvedValue({
      session_id: "session_saved",
      messages: [],
      preferences: {
        workspace_mode: "mastery_path",
        mastery_path_id: "topic_created",
        mastery_session_mode: "study",
      },
    });
    render(view("topic_created", "session_saved"));
    await waitFor(() =>
      expect(screen.getByTestId("loading")).toHaveTextContent("false"),
    );
    act(() => screen.getByRole("button", { name: "ask" }).click());
    await waitFor(() => expect(starts()).toHaveLength(1));
    const event = (seq: number, type: string, metadata: Record<string, unknown> = {}) =>
      mocks.emit?.({
        type,
        seq,
        turn_id: "turn_1",
        session_id: "session_saved",
        timestamp: seq,
        source: "turn_runtime",
        stage: "",
        content: "",
        metadata,
      });
    await act(async () => {
      event(1, "session", { session_id: "session_saved", turn_id: "turn_1" });
      event(2, "session_meta", { mastery_path_id: movedTo });
    });
    // The rest of the turn still belongs to this page.
    expect(mocks.replace).not.toHaveBeenCalled();
    await act(async () => event(3, "done", { status: "completed" }));
    await waitFor(() =>
      expect(mocks.replace).toHaveBeenCalledWith(page, { scroll: false }),
    );
  });

  it("refreshes the learning map without reloading an existing conversation", async () => {
    mocks.topic.mockResolvedValue(topic("topic_created"));
    mocks.sessions.mockResolvedValue([{ session_id: "session_saved" }]);
    mocks.getSession.mockResolvedValue({
      session_id: "session_saved",
      messages: [],
      preferences: {
        workspace_mode: "mastery_path",
        mastery_path_id: "topic_created",
        mastery_session_mode: "study",
      },
    });
    const rendered = render(view("topic_created", "session_saved"));
    await waitFor(() =>
      expect(screen.getByTestId("loading")).toHaveTextContent("false"),
    );
    const loads = mocks.getSession.mock.calls.length;
    const topics = mocks.topic.mock.calls.length;
    mocks.revision++;
    rendered.rerender(view("topic_created", "session_saved"));
    await waitFor(() =>
      expect(mocks.topic.mock.calls.length).toBeGreaterThan(topics),
    );
    expect(mocks.getSession).toHaveBeenCalledTimes(loads);
    expect(screen.getByTestId("loading")).toHaveTextContent("false");
  });

  it("reads the learning map again when one read of it fails", async () => {
    mocks.topic.mockResolvedValue(topic("topic_created"));
    const rendered = render(view("topic_created"));
    await waitFor(() =>
      expect(screen.getByTestId("mastered")).toHaveTextContent("0"),
    );

    const moved = topic("topic_created");
    moved.map.counts.mastered = 1;
    mocks.topic.mockReset();
    mocks.topic
      .mockRejectedValueOnce(new Error("HTTP 500"))
      .mockResolvedValue(moved);
    // The chapter moved on, and this is the only announcement of it.
    mocks.revision++;
    rendered.rerender(view("topic_created"));

    await waitFor(
      () => expect(screen.getByTestId("mastered")).toHaveTextContent("1"),
      { timeout: 3000 },
    );
  });

  it("discards an in-flight session snapshot after switching paths", async () => {
    const pending = deferred<Record<string, unknown>>();
    mocks.topic.mockImplementation((id: string) =>
      Promise.resolve(topic(id)),
    );
    mocks.sessions.mockResolvedValue([{ session_id: "session_old" }]);
    mocks.getSession.mockReturnValue(pending.promise);
    const rendered = render(view("topic_old", "session_old"));
    await waitFor(() => expect(mocks.getSession).toHaveBeenCalled());
    const signal = mocks.getSession.mock.calls[0][1] as AbortSignal;
    rendered.rerender(view("topic_next"));
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(signal.aborted).toBe(true);
    await act(async () =>
      pending.resolve({ session_id: "session_old", messages: [] }),
    );
    expect(screen.getByTestId("server-id")).toHaveTextContent("none");
    expect(starts()).toHaveLength(1);
  });

  it("ignores an old membership response after navigating to a new draft", async () => {
    const membership = deferred<unknown[]>();
    mocks.topic.mockImplementation((id: string) =>
      Promise.resolve(topic(id)),
    );
    mocks.sessions.mockReturnValue(membership.promise);
    const rendered = render(view("topic_old", "old_session"));
    await waitFor(() => expect(mocks.sessions).toHaveBeenCalled());
    rendered.rerender(view("topic_next"));
    await waitFor(() => expect(starts()).toHaveLength(1));
    await act(async () =>
      membership.resolve([{ session_id: "old_session" }]),
    );
    expect(starts()).toHaveLength(1);
    expect(screen.getByTestId("error")).toBeEmptyDOMElement();
  });
});

it("says the step the learner started in the conversation it was started for", () => {
  const submit = vi.fn(() => true);
  function Conversation({ id, loading = false }: { id: string; loading?: boolean }) {
    useMasteryOpening({
      pathId: "topic",
      topicReady: true,
      hasMessages: true,
      sessionLoading: loading,
      sessionError: null,
      sessionMode: "study",
      openingMode: null,
      isStreaming: false,
      submit,
      sessionKey: id,
    });
    return null;
  }
  setPendingPrompt("Start the chapter test", masteryNextStepScope("lesson"));
  const other = render(<Conversation id="other" />);
  expect(submit).not.toHaveBeenCalled();
  other.unmount();

  const lesson = render(<StrictMode><Conversation id="lesson" loading /></StrictMode>);
  expect(submit).not.toHaveBeenCalled();
  lesson.rerender(<StrictMode><Conversation id="lesson" /></StrictMode>);
  lesson.rerender(<StrictMode><Conversation id="lesson" /></StrictMode>);
  expect(submit).toHaveBeenCalledTimes(1);
  expect(submit).toHaveBeenCalledWith("Start the chapter test");
});

it("only admits the exact committed draft and configuration", () => {
  const ready = {
    binding: { routeKey: "topic:new", draftKey: "draft-new" },
    routeKey: "topic:new",
    sessionKey: "draft-new",
    workspaceMode: "mastery_path",
    masteryPathId: "topic",
    pathId: "topic",
    masterySessionMode: "outline",
  };
  expect(isMasteryDraftSendReady(ready)).toBe(true);
  // The learner may change the mode before the first message.
  expect(isMasteryDraftSendReady({ ...ready, masterySessionMode: "study" })).toBe(true);
  for (const override of [
    { binding: null },
    { sessionKey: "old-session" },
    { sessionKey: "draft-old" },
    { routeKey: "other:new" },
    { workspaceMode: "chat" },
    { masteryPathId: "other" },
    { masterySessionMode: null },
  ])
    expect(isMasteryDraftSendReady({ ...ready, ...override })).toBe(
      false,
    );
});
