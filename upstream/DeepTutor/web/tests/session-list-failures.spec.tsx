import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import ConnectedAgents from "@/components/agents/ConnectedAgents";
import SessionList from "@/components/SessionList";
import { projectLabel } from "@/lib/chat-import/shared";
import type { SessionSummary } from "@/lib/session-api";

const mocks = vi.hoisted(() => ({ notify: vi.fn(), detect: vi.fn(), connections: vi.fn(), disconnect: vi.fn() }));
vi.mock("@/lib/notifications", () => ({ notify: mocks.notify }));
vi.mock("@/lib/ask-confirm", () => ({ askConfirm: async () => true }));
vi.mock("@/lib/subagents-api", () => ({
  detectSubagents: mocks.detect, listSubagentConnections: mocks.connections,
  disconnectSubagent: mocks.disconnect, connectSubagent: vi.fn(),
}));
const row = { id: "s1", session_id: "s1", title: "光合作用", created_at: 1, updated_at: 1, message_count: 2 } as SessionSummary;
const offline = () => Promise.reject(new TypeError("Failed to fetch"));

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

it("says that a conversation was not deleted or renamed", async () => {
  render(<SessionList sessions={[row]} activeSessionId={null} onSelect={vi.fn()} onRename={offline} onDelete={offline} />);
  fireEvent.click(screen.getByRole("button", { name: "Delete chat" }));
  await waitFor(() => expect(mocks.notify).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole("button", { name: "Rename chat" }));
  fireEvent.change(screen.getByDisplayValue("光合作用"), { target: { value: "暗反应" } });
  fireEvent.keyDown(screen.getByDisplayValue("暗反应"), { key: "Enter" });
  await waitFor(() => expect(mocks.notify).toHaveBeenCalledTimes(2));
  for (const [text, options] of mocks.notify.mock.calls) {
    expect(text).not.toMatch(/fetch/i);
    expect(options).toEqual({ tone: "error" });
  }
  expect(screen.getByDisplayValue("暗反应")).toBeInTheDocument();
});

it("tells agents that could not be read from having none, and keeps one whose program is gone", async () => {
  mocks.detect.mockImplementationOnce(offline).mockResolvedValue([]);
  mocks.connections.mockResolvedValue([{ name: "我的助手", agent_kind: "codex", cwd: "" }]);
  render(<ConnectedAgents />);
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await screen.findByText("我的助手");
  mocks.disconnect.mockImplementation(offline);
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  await waitFor(() => expect(mocks.notify).toHaveBeenCalledTimes(1));
});

it("names a project after its folder on Windows too", () => {
  expect(projectLabel("D:\\课程\\生物化学")).toBe("生物化学");
  expect(projectLabel("/home/me/notes")).toBe("notes");
});
