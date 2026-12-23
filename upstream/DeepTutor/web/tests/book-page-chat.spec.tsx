import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";
import type { Book, Page } from "@/lib/book-types";

initI18n("en");

const wire = vi.hoisted(() => ({
  receive: (_event: unknown): void => {},
  sent: [] as Record<string, unknown>[],
  acked: [] as Record<string, unknown>[],
  accept: true,
  session: {} as Record<string, unknown>,
}));

vi.mock("@/features/chat/transport/UnifiedTurnClient", () => ({
  UnifiedTurnClient: class {
    constructor(receive: (event: unknown) => void) { wire.receive = receive; }
    connect() {}
    disconnect() {}
    setResumeState() {}
    send(message: Record<string, unknown>) { wire.sent.push(message); }
    async sendAwaitingAck(message: Record<string, unknown>) { wire.acked.push(message); return wire.accept; }
  },
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: async () => wire.session,
}));
vi.mock("@/context/AppShellContext", () => ({ useAppShell: () => ({ language: "en" }) }));
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch: async () => new Response("{}"),
}));
vi.mock("@/components/common/AssistantResponse", () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/components/common/UnifiedModelControl", () => ({
  UnifiedModelControl: ({ disabled }: { disabled: boolean }) => <button type="button" disabled={disabled}>model</button>,
}));
vi.mock("@/components/workspaces/WorkspaceSourceStatus", () => ({ WorkspaceSourceStatus: () => null }));

const { default: BookChatPanel } = await import("@/app/(workspace)/learning/books/components/BookChatPanel");

const book = { id: "b1", language: "en", content_workspace_id: "w1" } as unknown as Book;
const page = { id: "p1", title: "Membranes" } as unknown as Page;
let seq = 0;
const send = (type: string, metadata: object = {}, content = "") => act(() => wire.receive({
  type, metadata, content, source: "chat", stage: "", session_id: "s1", turn_id: "t1", seq: (seq += 1), timestamp: 1,
}));
const box = () => screen.getByRole<HTMLTextAreaElement>("textbox");
const write = (value: string) => {
  fireEvent.change(box(), { target: { value } });
  fireEvent.keyDown(box(), { key: "Enter" });
};
const question = { waiting_version: 1, tool_metadata: { ask_user: { questions: [
  { id: "q1", prompt: "Where shall we start?", options: [{ label: "Structure" }, { label: "Transport" }] },
] } } };

beforeEach(() => {
  wire.sent.length = 0; wire.acked.length = 0; wire.accept = true; seq = 0;
  wire.session = { messages: [
    { id: 1, role: "user", content: "Why?", created_at: 1 },
    { id: 2, role: "assistant", content: "Because.", created_at: 2 },
  ] };
});
afterEach(cleanup);

it("brings the saved questions back when its first read is dropped", async () => {
  // React runs effects twice here, as a page that arrives in parts does.
  render(<StrictMode><BookChatPanel book={book} page={page} open onClose={() => {}} initialSessionId="s1" /></StrictMode>);
  expect(await screen.findByText("Because.")).toBeTruthy();
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "model" }).disabled).toBe(false));
});

it("lets the reader stop an answer and ask again", () => {
  render(<BookChatPanel book={book} page={page} open onClose={() => {}} />);
  write("Why?");
  expect(wire.sent[0]).toMatchObject({ content: "Why?", book_references: [{ book_id: "b1", page_ids: ["p1"] }] });
  send("session", { session_id: "s1", turn_id: "t1" });
  send("content", {}, "Half");
  fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
  expect(wire.acked[0]).toMatchObject({ type: "cancel_turn", turn_id: "t1" });
  send("done", { status: "cancelled" });
  expect(screen.queryByRole("button", { name: "Stop generating" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Regenerate/ }));
  expect(wire.sent.at(-1)).toMatchObject({ type: "start_turn", content: "Why?" });
});

it("shows a question of the assistant and passes a typed answer to it", async () => {
  render(<BookChatPanel book={book} page={page} open onClose={() => {}} />);
  write("Teach me");
  send("session", { session_id: "s1", turn_id: "t1" });
  send("tool_result", question);
  expect(screen.getByText("Transport")).toBeTruthy();
  write("With its history");
  await waitFor(() => expect(wire.acked).toHaveLength(1));
  expect(wire.acked[0]).toMatchObject({ type: "submit_user_reply", text: "With its history", waiting_version: 1 });
  expect(box().value).toBe("");
});

it("gives a refused answer back to the reader", async () => {
  wire.accept = false;
  render(<BookChatPanel book={book} page={page} open onClose={() => {}} />);
  write("Teach me");
  send("session", { session_id: "s1", turn_id: "t1" });
  send("tool_result", question);
  write("With its history");
  await waitFor(() => expect(box().value).toBe("With its history"));
  expect(wire.sent).toHaveLength(1);
});

it("sends the answer to a question that outlived its turn as the next one (ADR 0049)", async () => {
  render(<BookChatPanel book={book} page={page} open onClose={() => {}} />);
  write("Teach me");
  send("session", { session_id: "s1", turn_id: "t1" });
  send("tool_result", question);
  send("done", { status: "completed", open_question: true });
  expect(screen.queryByText(/No answer/)).toBeNull();
  fireEvent.click(screen.getByText("Transport"));
  fireEvent.click(screen.getByRole("button", { name: "Submit" }));
  await waitFor(() => expect(wire.sent.at(-1)).toMatchObject({ type: "start_turn", content: "Transport", session_id: "s1" }));
  expect(wire.acked).toHaveLength(0);
});
