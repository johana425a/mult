// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
const stored = vi.hoisted(() => new Map<string, { text: string; attachments: [] }>());
vi.mock("@/lib/workspace-drafts", async (original) => ({
  ...(await original<typeof import("@/lib/workspace-drafts")>()),
  saveWorkspaceDraft: async (draft: { text: string; attachments: [] }, workspace: string, path: string) => {
    if (draft.text) stored.set(workspace + path, draft); else stored.delete(workspace + path);
  },
  readWorkspaceDraft: async (workspace: string, path: string) => stored.get(workspace + path),
}));
vi.mock("@/components/education/DesktopWorkspaceInteractions", () => ({ WorkspaceInteractions: () => null }));

import { HarnessWorkspaceAgent } from "@/components/education/HarnessWorkspaceAgent";
import { conversationDraftPath } from "@/lib/workspace-drafts";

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
  // The page may still be reading its sessions and drafts: let that finish too.
  await act(async () => { fireEvent.change(box, { target: { value: text } }); });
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
    await act(() => new Promise((resolve) => setTimeout(resolve, 5)));
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(api.turn).toHaveBeenCalledTimes(1));
  });
});

describe("sessions that arrive late", () => {
  let arrive: (value: object) => void;
  beforeEach(() => {
    api.sessions.mockReturnValue(new Promise((resolve) => { arrive = resolve; }));
    api.events.mockImplementation(async (id: string) => ({ session: session(id), events: [], next_seq: -1, pending_approvals: [] }));
  });
  const names = () => [...document.querySelectorAll("aside section:last-child button.block")].map((item) => item.textContent);

  it("leave the learner in the session of the task that was sent meanwhile", async () => {
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.submit(box.form!);
    await waitFor(() => expect(box.value).toBe(""));
    await act(async () => arrive({ sessions: [session("s1", "昨天")] }));
    expect(names()).toEqual(["整理我的笔记", "昨天"]);
    await type("再列一次");
    fireEvent.submit(box.form!);
    await waitFor(() => expect(api.turn).toHaveBeenLastCalledWith("workspace-1", "再列一次", null, "workspace"));
  });

  it("do not take the place of the session that is being opened", async () => {
    let open = (_: object) => {};
    api.newSession.mockReturnValue(new Promise((resolve) => { open = resolve; }));
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.submit(box.form!);
    await waitFor(() => expect(api.newSession).toHaveBeenCalled());
    await act(async () => arrive({ sessions: [session("s1", "昨天")] }));
    expect(box.value).toBe("整理我的笔记");
    await act(async () => open({ session: session("workspace-1") }));
    await waitFor(() => expect(box.disabled || box.value).toBe(""));
    expect(names()).toEqual(["整理我的笔记", "昨天"]);
    fireEvent.click(screen.getByRole("button", { name: "昨天" }));
    await waitFor(() => expect(api.events).toHaveBeenCalledWith("s1", -1));
    expect(box.value).toBe("");
  });

  it("name a session once, also when they already hold the new one", async () => {
    render(<HarnessWorkspaceAgent />);
    const box = await type("整理我的笔记");
    fireEvent.submit(box.form!);
    await waitFor(() => expect(box.value).toBe(""));
    await act(async () => arrive({ sessions: [session("workspace-1", "整理我的笔记"), session("s1", "昨天")] }));
    expect(names()).toEqual(["整理我的笔记", "昨天"]);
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

describe("a task that did not finish", () => {
  const ended = (outcome: string, error?: object) => {
    api.sessions.mockResolvedValue({ sessions: [session("s1", "列出文件")] });
    api.events.mockResolvedValue({
      session: session("s1", "列出文件"), next_seq: 1, pending_approvals: [],
      events: [
        { seq: 0, type: "user/message", timestamp: "", text: "列出文件" },
        { seq: 1, type: "turn/end", timestamp: "", outcome, error },
      ],
    });
    render(<HarnessWorkspaceAgent />);
  };
  const line = async () => (await screen.findByText("列出文件", { selector: "pre" })).closest("article")!.nextElementSibling;

  it("says why, with the way to the model settings when they are the reason", async () => {
    ended("error", { code: "PI_AI_ERROR", message: "The selected model account needs authorization. Reconnect it in model settings." });
    expect((await line())!.getAttribute("data-turn-failure")).toBe("setup_needed");
    expect(document.querySelector('[data-turn-failure] a[href="/connect"]')).toBeTruthy();
    expect(document.body.textContent).not.toContain("needs authorization");
  });

  it.each([
    ["error", { code: "EMPTY_RESPONSE", message: 'model "x" returned a completed response with no content' }, "incomplete"],
    ["error", { code: "TRANSPORT", message: "The model connection was interrupted." }, "connection"],
    ["error", undefined, "incomplete"],
    ["max-tokens", undefined, "incomplete"],
    ["interrupted", undefined, "incomplete"],
  ])("%s %j", async (outcome, error, kind) => {
    ended(outcome, error);
    expect((await line())!.getAttribute("data-turn-failure")).toBe(kind);
  });

  it("says that the learner stopped it, and nothing about one that finished", async () => {
    ended("aborted");
    expect((await line())!.textContent).toBe("Stopped.");
    cleanup();
    ended("completed");
    expect(await line()).toBeNull();
  });
});

describe("a lost connection", () => {
  it("is not reported any more once the session answers again", async () => {
    api.sessions.mockResolvedValue({ sessions: [session("s1", "列出文件")] });
    api.events.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    render(<HarnessWorkspaceAgent />);
    await screen.findByRole("alert");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull(), { timeout: 6000 });
  }, 10000);
});

describe("a task that is not sent yet", () => {
  const box = () => document.getElementById("workspace-agent-prompt") as HTMLTextAreaElement;
  beforeEach(() => {
    api.events.mockImplementation(async (id: string) => ({ session: session(id), events: [], next_seq: -1, pending_approvals: [] }));
  });

  it("is there again after a look at another session and another page", async () => {
    api.sessions.mockResolvedValue({ sessions: [session("d1", "第一"), session("d2", "第二")] });
    const page = render(<HarnessWorkspaceAgent />);
    await screen.findByRole("button", { name: "第一" });
    await type("写到一半");
    fireEvent.click(screen.getByRole("button", { name: "第二" }));
    await waitFor(() => expect(box().value).toBe(""));
    await type("另一件事");
    page.unmount();
    expect([...stored.values()].map((draft) => draft.text)).toEqual(["写到一半", "另一件事"]);

    render(<HarnessWorkspaceAgent />);
    await waitFor(() => expect(box().value).toBe("写到一半"));
    fireEvent.click(screen.getByRole("button", { name: "第二" }));
    await waitFor(() => expect(box().value).toBe("另一件事"));
    fireEvent.submit(box().form!);
    await waitFor(() => expect([...stored.values()].map((draft) => draft.text)).toEqual(["写到一半"]));
  });

  it("is there again after a restart", async () => {
    stored.set(conversationDraftPath("r1"), { text: "昨天写的", attachments: [] });
    api.sessions.mockResolvedValue({ sessions: [session("r1", "第一")] });
    render(<HarnessWorkspaceAgent />);
    await waitFor(() => expect(box().value).toBe("昨天写的"));
  });

  it("goes along to the session that is still loading", async () => {
    let loaded = (_: object) => {};
    api.sessions.mockReturnValue(new Promise((resolve) => { loaded = resolve; }));
    render(<HarnessWorkspaceAgent />);
    await type("马上就写");
    loaded({ sessions: [session("late", "第一")] });
    await screen.findByRole("button", { name: "第一" });
    expect(box().value).toBe("马上就写");
  });
});
