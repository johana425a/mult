// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { SessionsNotLoaded } from "@/components/sidebar/SessionsNotLoaded";
import { isNavActive } from "@/components/sidebar/nav-entries";
import { DeleteTurnButton } from "@/features/chat/messages/ChatMessageList";
import { ConnectModelLink, TurnFailureLine } from "@/features/chat/messages/TurnEndLine";
import { createBackgroundJobs } from "@/lib/desktop-controls/background-jobs";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("keeps trying to read the conversations, and lets the learner try at once", () => {
  vi.useFakeTimers();
  const reload = vi.fn(async () => undefined);
  const { unmount } = render(<SessionsNotLoaded onReload={reload} />);
  expect(screen.queryByText("No conversations yet")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(reload).toHaveBeenCalledTimes(1);
  act(() => void vi.advanceTimersByTime(5000));
  expect(reload).toHaveBeenCalledTimes(2);
  unmount();
  vi.advanceTimersByTime(20000);
  expect(reload).toHaveBeenCalledTimes(2);
});

it("leads to the model page only when the model is what is missing", () => {
  const { rerender } = render(<TurnFailureLine kind="model_needed" onRetry={() => undefined} />);
  expect(screen.getByRole("link", { name: "Connect model" })).toHaveAttribute("href", "/connect");
  rerender(<ConnectModelLink kind="setup_needed" />);
  expect(screen.getByRole("link", { name: "Connect model" })).toBeInTheDocument();
  for (const kind of ["address_wrong", "no_tools"] as const) {
    rerender(<TurnFailureLine kind={kind} onRetry={() => undefined} />);
    expect(screen.getByRole("link", { name: "Connect model" })).toBeInTheDocument();
  }
  rerender(<TurnFailureLine kind="busy" onRetry={() => undefined} />);
  expect(screen.queryByRole("link")).toBeNull();
});

it("marks New chat only on the empty page", () => {
  expect(isNavActive("/chat", "/chat")).toBe(true);
  expect(isNavActive("/chat/s-1", "/chat")).toBe(false);
  expect(isNavActive("/settings/models", "/settings")).toBe(true);
});

it("takes Escape as a no to deleting a turn", () => {
  const remove = vi.fn();
  const outside = vi.fn();
  render(<div onKeyDown={outside}><DeleteTurnButton onDelete={remove} /></div>);
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  // The focus is on Cancel, so neither Escape nor Enter deletes anything.
  expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(screen.queryByText("Delete this turn?")).toBeNull();
  expect(remove).not.toHaveBeenCalled();
  expect(outside).not.toHaveBeenCalled();
});

it("shows a number of background jobs in the message box only while one runs", async () => {
  const jobs = vi.fn(async (): Promise<unknown> => ({ jobs: [] }));
  const Jobs = createBackgroundJobs(React, null as never, {
    O1: jobs, RL: (body: unknown) => ({ body: JSON.stringify(body) }), OM: () => "",
  } as never, (text: string) => text, (() => null) as never);
  const { rerender } = render(<Jobs compact sessionId="workspace-1" />);
  const toggle = await screen.findByRole("button", { name: /Background jobs · 0 active/ });
  expect(toggle).toHaveTextContent("");
  rerender(<Jobs sessionId="workspace-1" />);
  await waitFor(() => expect(screen.getByRole("button", { name: /0 active/ })).toHaveTextContent("Background jobs0"));
  cleanup();
  jobs.mockResolvedValue({ jobs: [{ id: "job-1", session_id: "workspace-1", status: "running", label: "Tests" }] });
  render(<Jobs compact sessionId="workspace-1" />);
  expect(await screen.findByRole("button", { name: /1 active/ })).toHaveTextContent("Background jobs1");
});
