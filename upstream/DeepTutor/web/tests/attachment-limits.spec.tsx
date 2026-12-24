import { act, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({
  fetch: vi.fn(),
  extension: null as null | { dirty: boolean; save: () => Promise<void> },
}));

vi.mock("@/lib/api", () => ({ apiFetch: calls.fetch, apiUrl: (path: string) => path }));
vi.mock("@/features/settings/store/SettingsStore", () => {
  const draft = { max_file_mb: 60, max_total_mb: 80, max_chars_per_doc: 200_000, max_chars_total: 150_000 };
  const settings = {
    registerExtension: (_key: string, entry: typeof calls.extension) => {
      if (entry) calls.extension = entry;
    },
    pendingExtensionPayload: () => draft,
  };
  return { useSettings: () => settings };
});

const MB = 1024 ** 2;
const answer = (file: number, total: number) => ({
  ok: true,
  json: async () => ({
    settings: { max_file_mb: file, max_total_mb: total, max_chars_per_doc: 200_000, max_chars_total: 150_000 },
    effective: { max_file_bytes: file * MB, max_total_bytes: total * MB },
    bounds: { max_file_mb: [1, 1024], max_total_mb: [1, 2048], chars: [1000, 5_000_000] },
  }),
});

beforeEach(() => {
  vi.resetModules();
  calls.fetch.mockReset();
  calls.extension = null;
});

it("counts in an open message box as soon as the learner has raised it", async () => {
  calls.fetch.mockImplementation(async (_url: string, options?: RequestInit) =>
    options?.method === "PUT" ? answer(60, 80) : answer(20, 25),
  );
  const { useAttachmentLimits } = await import("@/lib/attachment-limits");
  const { default: Section } = await import("@/features/settings/sections/AttachmentsSettingsSection");
  function MessageBox() {
    const { maxFileBytes, maxTotalBytes } = useAttachmentLimits();
    return <output>{`${maxFileBytes / MB} of ${maxTotalBytes / MB}`}</output>;
  }
  render(
    <>
      <MessageBox />
      <Section />
    </>,
  );
  expect(screen.getByText("20 of 25")).toBeInTheDocument();
  await waitFor(() => expect(calls.extension?.dirty).toBe(true));
  await act(async () => calls.extension?.save());
  expect(screen.getByText("60 of 80")).toBeInTheDocument();
});

it("keeps the built-in limits while the service does not answer", async () => {
  calls.fetch.mockRejectedValue(new TypeError("Failed to fetch"));
  const { useAttachmentLimits } = await import("@/lib/attachment-limits");
  function MessageBox() {
    return <output>{useAttachmentLimits().maxFileBytes / MB}</output>;
  }
  render(<MessageBox />);
  await waitFor(() => expect(calls.fetch).toHaveBeenCalledTimes(1));
  expect(screen.getByText("20")).toBeInTheDocument();
});
