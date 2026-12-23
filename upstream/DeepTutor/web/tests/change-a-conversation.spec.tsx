import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";
import { buildVisiblePath } from "@/lib/message-branches";

initI18n("zh");

const fixture = vi.hoisted(() => ({
  sent: [] as Array<Record<string, unknown>>,
  messages: [] as Array<Record<string, unknown>>,
  choices: {} as Record<string, number>,
  /** What the service answers to a deletion: the ids it removed, or its refusal. */
  removed: [] as number[] | Error,
  asked: [] as number[],
  saved: [] as Array<Record<string, number>>,
  notices: [] as string[],
  /** What the edit box hears: may it close? */
  sentChange: [] as boolean[],
}));

vi.mock("@/lib/notifications", async (original) => ({
  ...(await original<typeof import("@/lib/notifications")>()),
  notify: (text: string) => { fixture.notices.push(text); },
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    connected = true;
    cursorTurnId = null;
    connect() {}
    disconnect() {}
    setResumeState() {}
    rewritePending() {}
    onConnectionState = () => () => undefined;
    sendAwaitingAck(message: Record<string, unknown>) {
      fixture.sent.push(message);
      return Promise.resolve(true);
    }
    send = this.sendAwaitingAck;
  },
}));

vi.mock("@/lib/resolved-model", async (original) => ({
  ...(await original<typeof import("@/lib/resolved-model")>()),
  saveSessionModel: async () => {},
}));

vi.mock("@/lib/session-api", () => ({
  getSession: async () => ({
    id: "s1", session_id: "s1", title: "酶", created_at: 1, updated_at: 2, status: "completed",
    preferences: { selected_branches: fixture.choices }, messages: fixture.messages,
  }),
  deleteMessage: async (_session: string, id: number) => {
    fixture.asked.push(id);
    if (fixture.removed instanceof Error) throw fixture.removed;
    return fixture.removed;
  },
  updateBranchSelection: async (_session: string, choices: Record<string, number>) => {
    fixture.saved.push(choices);
  },
}));

const row = (id: number, parent: number | null, role: string, content: string) => ({
  id, role, content, parent_message_id: parent, session_id: "s1", events: [], attachments: [],
  created_at: id, capability: "chat",
});

function Page({ question }: { question: number }) {
  const { state, loadSession, sendMessage, deleteTurn, editMessage } = useChatStateAdapter();
  const shown = buildVisiblePath(state.messages, state.selectedBranches).messages;
  return (
    <>
      <button onClick={() => void loadSession("s1")}>Load</button>
      <button onClick={() => void sendMessage("什么是抑制剂？")}>Ask</button>
      <button onClick={() => void deleteTurn(question)}>Delete</button>
      <button onClick={async () => fixture.sentChange.push(await editMessage(question, "底物是什么？"))}>
        Change
      </button>
      <output>{shown.map((message) => message.content).join(" / ")}</output>
    </>
  );
}

const press = (name: string) => act(async () => { fireEvent.click(screen.getByText(name)); });
const shown = () => screen.getByRole("status").textContent;

async function open(question: number) {
  render(<ChatStateAdapterProvider><Page question={question} /></ChatStateAdapterProvider>);
  await press("Load");
}

beforeEach(() => {
  fixture.messages = [
    row(1, null, "user", "什么是酶？"),
    row(2, 1, "assistant", "酶是催化剂。"),
    row(3, 2, "user", "什么是底物？"),
    row(4, 3, "assistant", "底物是被催化的物质。"),
    row(5, 4, "user", "什么是辅酶？"),
    row(6, 5, "assistant", "辅酶是有机小分子。"),
  ];
  fixture.choices = {};
  fixture.removed = [];
});

afterEach(() => {
  cleanup();
  fixture.sent = [];
  fixture.asked = [];
  fixture.saved = [];
  fixture.notices = [];
  fixture.sentChange = [];
});

it("keeps what came after a deleted question, and the next question follows it", async () => {
  fixture.removed = [3, 4];
  await open(3);
  await press("Delete");
  expect(shown()).toBe("什么是酶？ / 酶是催化剂。 / 什么是辅酶？ / 辅酶是有机小分子。");
  await press("Ask");
  expect(shown()).toBe("什么是酶？ / 酶是催化剂。 / 什么是辅酶？ / 辅酶是有机小分子。 / 什么是抑制剂？ / ");
  // Any other parent would split the conversation, and hide one half of it.
  expect(fixture.sent.find((message) => message.type === "start_turn")).toMatchObject({
    parent_message_id: 6,
  });
  expect(fixture.saved).toEqual([]);
});

it("keeps the rest when the first question goes", async () => {
  fixture.removed = [1, 2];
  await open(1);
  await press("Delete");
  expect(shown()).toBe("什么是底物？ / 底物是被催化的物质。 / 什么是辅酶？ / 辅酶是有机小分子。");
});

it("takes only what the service removed", async () => {
  // The first answer was written again after a later question had failed.
  fixture.messages = [
    ...fixture.messages.slice(0, 2),
    row(3, 2, "user", "什么是底物？"),
    row(4, 1, "assistant", "酶是蛋白质催化剂。"),
  ];
  fixture.choices = { "1": 4 };
  fixture.removed = [3];
  await open(3);
  await press("Delete");
  expect(shown()).toBe("什么是酶？ / 酶是蛋白质催化剂。");
});

it("stays in the branch that was on screen", async () => {
  // The first question was asked in two ways, and the first way went on longer.
  fixture.messages = [
    ...fixture.messages,
    row(7, null, "user", "酶是什么？"),
    row(8, 7, "assistant", "酶是一类蛋白质。"),
    row(9, 8, "user", "它怎么工作？"),
    row(10, 9, "assistant", "它降低活化能。"),
  ];
  fixture.choices = { null: 7 };
  fixture.removed = [7, 8];
  await open(7);
  expect(shown()).toBe("酶是什么？ / 酶是一类蛋白质。 / 它怎么工作？ / 它降低活化能。");
  await press("Delete");
  expect(shown()).toBe("它怎么工作？ / 它降低活化能。");
  expect(fixture.saved).toEqual([{ null: 9 }]);
});

it("says why nothing was deleted", async () => {
  fixture.removed = new Error("Cannot delete a message while its turn is running or waiting for input");
  await open(3);
  await press("Delete");
  expect(fixture.notices).toEqual(["这条回答还在写，或者正在等你回复。先点「停止」，再删除。"]);
  expect(shown()).toContain("什么是底物？");

  fixture.notices = [];
  await press("Ask");
  await press("Delete");
  expect(fixture.asked).toEqual([3]);
  expect(fixture.notices).toEqual(["还有回答正在写。等它写完，或者先点「停止」，再删除。"]);
  expect(shown()).toContain("什么是底物？");
});

it("says why a changed question is not sent, and sends it afterwards", async () => {
  await open(3);
  await press("Ask");
  await press("Change");
  expect(fixture.sentChange).toEqual([false]);
  expect(fixture.notices).toEqual([
    "还有回答正在写。等它写完，或者先点「停止」，再发送。你改的内容还在。",
  ]);
  cleanup();

  fixture.sent = [];
  await open(3);
  await press("Change");
  expect(fixture.sentChange).toEqual([false, true]);
  expect(shown()).toBe("什么是酶？ / 酶是催化剂。 / 底物是什么？ / ");
  expect(fixture.sent.find((message) => message.type === "start_turn")).toMatchObject({
    content: "底物是什么？", parent_message_id: 2,
  });
});
