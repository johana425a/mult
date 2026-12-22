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
});
