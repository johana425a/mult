import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import {
  ChatStateAdapterProvider,
  useChatStateAdapter,
} from "@/features/chat/ChatStateAdapter";
import { useResearchOutlineContinuation } from "@/hooks/useResearchOutlineContinuation";
import { initI18n } from "@/i18n/init";

initI18n("en");

const fixture = vi.hoisted(() => ({
  sent: [] as Array<Record<string, unknown>>,
  session: {} as Record<string, unknown>,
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
  getSession: async () => JSON.parse(JSON.stringify(fixture.session)),
}));

const outline = [{ title: "竞争性抑制", overview: "" }];
const pdf = { type: "file", filename: "讲义.pdf", url: "/files/attachments/s1/a1/x.pdf", mime_type: "application/pdf", id: "a1" };
const picture = { type: "image", filename: "讲义.pdf p2 图片 1.png", url: "/files/attachments/s1/a1-e01/i.png", id: "a1-e01", embedded: true };
const references = {
  notebookReferences: [{ notebook_id: "n", record_ids: ["r"] }],
  historyReferences: ["h"],
  questionNotebookReferences: [7],
  bookReferences: [{ book_id: "b", page_ids: ["p"] }],
  readingReferences: [{ material_id: "rm_0123456789ab", revision: 3, locators: [2] }],
  memoryReferences: ["profile"],
  knowledgeBases: ["生化"],
  persona: "strict",
};

/** The question with everything it was asked with, and the outline that waits for a yes. */
function askedForAReport() {
  const row = { session_id: "s1", events: [], attachments: [], created_at: 1, capability: "deep_research" };
  return {
    id: "s1", session_id: "s1", title: "酶", created_at: 1, updated_at: 2, status: "completed", preferences: {},
    messages: [
      {
        ...row, id: 1, role: "user", content: "按讲义写一份报告", parent_message_id: null, attachments: [pdf, picture],
        metadata: { request_snapshot: { content: "按讲义写一份报告", capability: "deep_research", config: { mode: "report" }, ...references } },
      },
      { ...row, id: 2, role: "assistant", content: "大纲", parent_message_id: 1 },
    ],
  };
}

function Page() {
  const { state, loadSession } = useChatStateAdapter();
  const confirm = useResearchOutlineContinuation();
  const asked = state.messages.find((message) => message.role === "user");
  return (
    <>
      <button onClick={() => void loadSession("s1")}>Load</button>
      <button onClick={() => confirm(outline, "竞争性抑制剂的动力学", asked?.requestSnapshot?.config, asked?.requestSnapshot)}>
        Confirm
      </button>
    </>
  );
}

it("writes the report with everything its request came with, also after the page was opened again", async () => {
  fixture.session = askedForAReport();
  render(<ChatStateAdapterProvider><Page /></ChatStateAdapterProvider>);
  await act(async () => { fireEvent.click(screen.getByText("Load")); });
  await act(async () => { fireEvent.click(screen.getByText("Confirm")); });
  const sent = fixture.sent.find((message) => message.type === "start_turn");
  expect(sent).toMatchObject({
    content: "竞争性抑制剂的动力学",
    capability: "deep_research",
    config: { mode: "report", confirmed_outline: outline },
    notebook_references: references.notebookReferences,
    history_references: references.historyReferences,
    question_notebook_references: references.questionNotebookReferences,
    book_references: references.bookReferences,
    reading_references: references.readingReferences,
    memory_references: references.memoryReferences,
    knowledge_bases: references.knowledgeBases,
    persona: references.persona,
  });
  // The server takes the pictures out of the PDF itself. Sent along, they would
  // be the learner's own pictures, and every step of the report would carry them.
  expect(sent?.attachments).toHaveLength(1);
  expect((sent?.attachments as unknown[])[0]).toMatchObject({ filename: pdf.filename, url: pdf.url });
});
