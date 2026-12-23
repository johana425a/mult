// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  list: vi.fn(), sessions: vi.fn(), newSession: vi.fn(), events: vi.fn(), turn: vi.fn(), access: vi.fn(),
}));
vi.mock("@/lib/harness-workspace", async (original) => ({
  ...(await original<typeof import("@/lib/harness-workspace")>()),
  harnessWorkspaceAPI: api,
}));
vi.mock("@/components/education/AccessLevelControl", () => ({
  AccessLevelControl: ({ onChange }: { onChange: (level: string) => void }) => {
    React.useEffect(() => onChange("workspace"), [onChange]);
    return null;
  },
}));
vi.mock("@/components/education/DesktopWorkspaceInteractions", () => ({ WorkspaceInteractions: () => null }));

import { HarnessWorkspaceAgent } from "@/components/education/HarnessWorkspaceAgent";

const session = (id: string, title = "") => ({ id, title, workspace_id: "w1", cwd: "C:/notes", status: "idle", run_id: null });

beforeEach(() => {
  vi.clearAllMocks();
  api.list.mockResolvedValue({ workspaces: [{ id: "w1", title: "Notes", path: "C:/notes" }] });
  api.sessions.mockResolvedValue({ sessions: [] });
  api.newSession.mockResolvedValue({ session: session("workspace-1") });
  api.events.mockResolvedValue({ session: session("workspace-1"), events: [], next_seq: -1, pending_approvals: [] });
  api.access.mockResolvedValue({ default_access: "workspace" });
  api.turn.mockResolvedValue({ run_id: "r1", status: "idle" });
});
afterEach(cleanup);

async function type(text: string) {
  const box = document.getElementById("workspace-agent-prompt") as HTMLTextAreaElement;
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.change(box, { target: { value: text } });
  return box;
}

describe("the workspace assistant without a session", () => {
  it("opens one with the first task and names it after that task", async () => {
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.submit(box.form!);
    await waitFor(() => expect(api.turn).toHaveBeenCalledWith("workspace-1", "整理我的笔记", null, "workspace"));
    expect(api.newSession).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(box.value).toBe(""));
    expect(screen.getByRole("button", { name: "整理我的笔记" })).toBeTruthy();
  });

  it("keeps the task in the box when it is not accepted", async () => {
    api.turn.mockRejectedValue(new Error("busy"));
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.submit(box.form!);
    await screen.findByRole("alert");
    expect(box.value).toBe("整理我的笔记");
  });

  it("sends with Enter, and not with Shift+Enter or while a word is being composed", async () => {
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    fireEvent.compositionStart(box);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(api.access).not.toHaveBeenCalled();
    fireEvent.compositionEnd(box);
    await new Promise((resolve) => setTimeout(resolve, 5));
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(api.turn).toHaveBeenCalledTimes(1));
  });
});

describe("a task of the workspace assistant", () => {
  const events = [
    { seq: 0, type: "user/message", timestamp: "", text: "列出文件" },
    { seq: 1, type: "tool/call", timestamp: "", tool_name: "glob", arguments: { pattern: "*" } },
    { seq: 2, type: "tool/result", timestamp: "", tool_name: "glob", text: "第一讲.pdf" },
    { seq: 3, type: "tool/result", timestamp: "", tool_name: "read", text: "File not found", is_error: true },
    { seq: 4, type: "assistant/message", timestamp: "", text: "已整理到 **能量计算**。" },
  ];
  const sized = (name: "scrollHeight" | "clientHeight", value: number) =>
    vi.spyOn(HTMLElement.prototype, name, "get").mockReturnValue(value);

  beforeEach(() => {
    api.sessions.mockResolvedValue({ sessions: [session("s1", "列出文件")] });
    api.events.mockResolvedValue({ session: session("s1", "列出文件"), events, next_seq: 4, pending_approvals: [] });
  });
  afterEach(() => vi.restoreAllMocks());

  it("folds what a tool returned, unless it failed, and formats the answer", async () => {
    render(<HarnessWorkspaceAgent />);
    expect((await screen.findByText("第一讲.pdf")).closest("details")!.open).toBe(false);
    expect(screen.getByText("File not found").closest("details")!.open).toBe(true);
    await waitFor(() => expect(screen.getByText("能量计算").closest("strong")).toBeTruthy());
  });

  it("opens at its newest lines and stays where the learner scrolled to", async () => {
    sized("scrollHeight", 1600);
    sized("clientHeight", 500);
    render(<HarnessWorkspaceAgent />);
    const transcript = (await screen.findByText("第一讲.pdf")).closest<HTMLElement>("[data-chat-scroll-root]")!;
    expect(transcript.scrollTop).toBe(1600);
    transcript.scrollTop = 200;
    fireEvent.wheel(transcript, { deltaY: -40 });
    api.events.mockResolvedValue({
      session: session("s1", "列出文件"), next_seq: 5, pending_approvals: [],
      events: [{ seq: 5, type: "assistant/message", timestamp: "", text: "还有一份。" }],
    });
    await screen.findByText("还有一份。", undefined, { timeout: 5000 });
    expect(transcript.scrollTop).toBe(200);
  });

  it("keeps the task box on the screen while its transcript grows", async () => {
    const shown = vi.fn();
    Element.prototype.scrollIntoView = shown;
    let height = 200;
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(() => height);
    render(<HarnessWorkspaceAgent />);
    await screen.findByText("第一讲.pdf");
    expect(shown).not.toHaveBeenCalled();
    const box = await type("再列一次");
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(api.turn).toHaveBeenCalledTimes(1));
    height = 500;
    api.events.mockResolvedValue({
      session: session("s1", "列出文件"), next_seq: 5, pending_approvals: [],
      events: [{ seq: 5, type: "user/message", timestamp: "", text: "再列一次" }],
    });
    await waitFor(() => expect(shown).toHaveBeenCalledWith({ block: "nearest" }), { timeout: 5000 });
  });
});
