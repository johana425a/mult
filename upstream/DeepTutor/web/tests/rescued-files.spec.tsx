import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import RescuedFilesNotice from "@/components/common/RescuedFilesNotice";
import * as api from "@/lib/api";
import { rescuedText } from "@/lib/rescued-files";
import zh from "@/locales/zh/app.json";

const answer = (body: unknown) => ({ ok: true, json: async () => body }) as Response;
const conversations = { what: "conversations" as const, kept: "D:\\DeepSteam\\chat_history.db.damaged-1", saved: { sessions: 3, messages: 42 } };

afterEach(() => vi.restoreAllMocks());

it("says once what came back from a damaged file and where the old one is", async () => {
  const fetch = vi.spyOn(api, "apiFetch").mockResolvedValue(answer({ files: [conversations] }));
  render(<RescuedFilesNotice />);
  expect(await screen.findByText(/messages could be read/)).toBeTruthy();
  expect(screen.getByText(conversations.kept)).toBeTruthy();
  expect(rescuedText(conversations)[1]).toEqual({ rows: 42 });
  fetch.mockResolvedValue(answer({ files: [] }));
  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const [url, options] = fetch.mock.calls.at(-1)!;
  expect(String(url)).toMatch(/\/api\/system\/rescued-files\/seen/);
  expect(JSON.parse(String(options?.body))).toEqual({ kept: [conversations.kept] });
});

it("shows nothing when nothing was damaged or the service does not answer", async () => {
  const fetch = vi.spyOn(api, "apiFetch").mockResolvedValue(answer({ files: [] }));
  const { unmount } = render(<RescuedFilesNotice />);
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  expect(screen.queryByRole("dialog")).toBeNull();
  unmount();
  fetch.mockRejectedValue(new Error("offline"));
  render(<RescuedFilesNotice />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("has a Chinese sentence for every case", () => {
  for (const what of ["conversations", "workspaces", "learning", "classroom", "models", "reading", "tasks", "usage"] as const)
    for (const saved of [{}, { messages: 2 }]) {
      const [text] = rescuedText({ what, kept: "", saved: saved as Record<string, number> });
      expect((zh as Record<string, string>)[text]).toMatch(/损坏/);
    }
});
