import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, expect, it, vi } from "vitest";
import SessionViewerPanel, { type SessionViewerPanelHandle } from "@/components/chat/home/SessionViewerPanel";

vi.mock("@/components/chat/preview/FilePreviewDrawer", () => ({ FilePreviewBody: () => null, default: () => null }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function panel() {
  const ref = createRef<SessionViewerPanelHandle>();
  const Panel = SessionViewerPanel as unknown as React.ComponentType<Record<string, unknown>>;
  render(<Panel ref={ref} open sessionId="s1" onClose={vi.fn()} onAutoOpen={vi.fn()}
    activity={{ tools: [], sources: [], usage: null, artifacts: [], subagents: [] }} />);
  return ref;
}

it("opens a stored file in a window and offers no window for a file that has no address yet", async () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const ref = panel();
  act(() => ref.current!.openFileTab({ type: "file", filename: "sent.txt", mime_type: "text/plain", base64: "aGk=" }));
  await waitFor(() => expect(screen.getByLabelText("Download")).toBeTruthy());
  expect(screen.queryByLabelText("Open in a new window")).toBeNull();

  act(() => ref.current!.openFileTab({ type: "file", id: "a1", filename: "stored.txt", mime_type: "text/plain", url: "/files/attachments/s1/a1/stored.txt" }));
  fireEvent.click(await screen.findByLabelText("Open in a new window"));
  expect(open).toHaveBeenCalledTimes(1);
  expect(String(open.mock.calls[0][0])).toContain("/files/attachments/s1/a1/stored.txt");
});
