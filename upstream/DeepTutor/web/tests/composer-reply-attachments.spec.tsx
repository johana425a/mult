import { act, cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { initI18n } from "@/i18n/init";

initI18n("en");

interface ComposerProps {
  attachments: Array<{ filename: string }>;
  onAddFiles: (files: File[]) => Promise<void> | void;
  onSend: (content: string) => Promise<void>;
}
const shown = vi.hoisted(() => ({ props: null as unknown, notices: [] as string[] }));
const composer = () => shown.props as ComposerProps;

vi.mock("@/components/chat/home/ChatComposer", () => ({
  default: (props: unknown) => { shown.props = props; return null; },
}));
vi.mock("@/components/workspaces/WorkspaceSourceStatus", () => ({ WorkspaceSourceStatus: () => null }));
vi.mock("@/hooks/useLLMOptions", () => ({ useLLMOptions: () => ({ options: [], activeDefault: null }) }));
vi.mock("@/features/knowledge/api/catalog", async (original) => ({
  ...(await original<typeof import("@/features/knowledge/api/catalog")>()),
  listKnowledgeBases: async () => [],
}));
vi.mock("@/lib/subagents-api", async (original) => ({
  ...(await original<typeof import("@/lib/subagents-api")>()),
  getSubagentSettings: async () => ({}),
}));
vi.mock("@/lib/notifications", () => ({ notify: (text: string) => shown.notices.push(text) }));

const { default: StandaloneComposer } = await import("@/components/chat/home/StandaloneComposer");

async function answerWithFile(result: void | Promise<boolean>) {
  const onSubmit = vi.fn(() => result);
  render(<StandaloneComposer capabilities={[]} hasMessages isStreaming awaitingUserReply
    onSubmit={onSubmit} onCancelStreaming={() => {}} />);
  await act(async () => composer().onAddFiles([new File(["notes"], "notes.txt", { type: "text/plain" })]));
  await waitFor(() => expect(composer().attachments).toHaveLength(1));
  await act(async () => composer().onSend("My answer"));
  return onSubmit;
}

beforeEach(() => { shown.notices.length = 0; });
afterEach(cleanup);

it("keeps the files that a reply to a question could not carry, and says so", async () => {
  await answerWithFile(Promise.resolve(false));
  expect(composer().attachments.map((file) => file.filename)).toEqual(["notes.txt"]);
  expect(shown.notices).toHaveLength(1);
});

it.each([["a new message", undefined], ["a reply sent as a new message", Promise.resolve(true)]])(
  "empties the box after %s took the files", async (_name, result) => {
    await answerWithFile(result);
    expect(composer().attachments).toEqual([]);
    expect(shown.notices).toEqual([]);
  });

it("does not send files alone as the answer to a question", async () => {
  const onSubmit = await answerWithFile(undefined);
  onSubmit.mockClear();
  await act(async () => composer().onAddFiles([new File(["more"], "more.txt", { type: "text/plain" })]));
  await act(async () => composer().onSend("  "));
  expect(onSubmit).not.toHaveBeenCalled();
});
