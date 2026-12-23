import { StrictMode } from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MasteryStudy } from "@/components/space/learning/MasteryStudy";
import { ChatStateAdapterProvider } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { MASTERY_OPENING_SCOPE } from "@/lib/mastery-mode";
import { consumePendingPrompt } from "@/lib/pending-prompt";

initI18n("en");

const mocks = vi.hoisted(() => ({
  topic: vi.fn(),
  requests: [] as Record<string, unknown>[],
  router: { replace: vi.fn(), push: vi.fn() },
  search: new URLSearchParams(),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => mocks.router,
  useSearchParams: () => mocks.search,
  usePathname: () => "/learning/mastery/topic_new/sessions",
}));
vi.mock("@/lib/learning-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/learning-api")>()),
  fetchMasteryTopic: mocks.topic,
  fetchMasteryTopicSessions: vi.fn(async () => []),
  fetchMasteryAskHint: vi.fn(async () => ""),
  skipPendingQuestion: vi.fn(async () => undefined),
}));
vi.mock("@/hooks/useMasteryPathActivity", () => ({
  useMasteryPathActivity: () => ({ revision: 0, refresh: () => undefined }),
}));
// What stands around the conversation has tests of its own.
vi.mock("@/components/space/learning/MasteryComposer", () => ({ MasteryComposer: () => null }));
vi.mock("@/components/space/learning/StudyOutline", () => ({ StudyOutline: () => null }));
vi.mock("@/components/chat/home/ChatViewerBridges", () => ({ ChatViewerBridges: () => null }));
vi.mock("@/components/chat/home/LazySessionViewerPanel", () => ({ default: () => null }));
vi.mock("@/features/chat/messages", () => ({ ChatMessageList: () => null }));
vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    connect() {}
    disconnect() {}
    setResumeState() {}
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

const topic = (total: number) => ({
  path_id: "topic_new",
  name: "Enzymes",
  sources: [],
  map: { modules: [], counts: { mastered: 0, learning: 0, new: total, total } },
});
const starts = () => mocks.requests.filter((request) => request.type === "start_turn");
const button = (name: string | RegExp) => screen.getByRole("button", { name });

async function open(total: number) {
  mocks.topic.mockResolvedValue(topic(total));
  render(
    <StrictMode>
      <ChatStateAdapterProvider>
        <MasteryStudy pathId="topic_new" courseId="course_1" />
      </ChatStateAdapterProvider>
    </StrictMode>,
  );
  await waitFor(() => expect(button("Review")).toBeEnabled());
}

beforeEach(() => {
  mocks.requests.length = 0;
  consumePendingPrompt(MASTERY_OPENING_SCOPE);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

describe("a study conversation in which nothing has been said", () => {
  it("offers the ways to begin of the mode the learner changes to", async () => {
    await open(3);
    await act(async () => button("Review").click());
    expect(screen.queryByText("Reopening this session…")).toBeNull();
    expect(button("Study")).toBeEnabled();
    expect(starts()).toHaveLength(0);
  });

  it("opens the new conversation in the mode of the chosen way to begin", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: window.location.origin, pathname: "/", search: "", assign });
    await open(3);
    await act(async () => button("Review").click());
    await act(async () => button("Review what is due today").click());
    await waitFor(() => expect(assign).toHaveBeenCalledTimes(1));
    const opened = new URL(assign.mock.calls[0][0]);
    expect(opened.searchParams.get("mode")).toBe("review");
    expect(opened.searchParams.get("course")).toBe("course_1");
    expect(consumePendingPrompt(MASTERY_OPENING_SCOPE)).toBe("Review what is due today");
  });

  it("begins the outline with the one button of a goal that has none", async () => {
    await open(0);
    await act(async () => button("Design the outline with the tutor").click());
    await waitFor(() => expect(starts()).toHaveLength(1));
    expect(starts()[0]).toMatchObject({
      mastery_path_id: "topic_new",
      mastery_session_mode: "outline",
      content: "Design the outline for this goal with me.",
    });
  });
});
