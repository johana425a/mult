import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import AttachmentProcessingStatus from "@/components/chat/home/AttachmentProcessingStatus";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { selectAttachmentProcessing } from "@/features/chat/selectors/attachment-processing";
import { initI18n } from "@/i18n/init";
import type { MaterialProgress } from "@/lib/materials";

initI18n("zh");

const fetched = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch: fetched,
}));

beforeEach(() => fetched.mockReset().mockResolvedValue(new Response("{}")));

const SCAN: MaterialProgress = {
  state: "reading", units_read: 0, unit_count: 40, format: "pdf", recognized: true,
  empty: false, pictures: true, seconds_left: null, error: "",
};

/** What the page shows for one attached PDF after these words of the server. */
function show(rows: Array<[string, Partial<MaterialProgress>]>, isStreaming = true) {
  const events = rows.map(([phase, progress], at) => ({
    type: "progress", source: "attachment_parsing", stage: phase, content: phase, timestamp: at, session_id: "s 1",
    metadata: { attachment_id: "a", filename: "扫描教材.pdf", phase, progress: { ...SCAN, ...progress } },
  })) as unknown as StreamEvent[];
  const items = selectAttachmentProcessing([{ role: "user" }, { role: "assistant", events }], isStreaming);
  const { container } = render(<AttachmentProcessingStatus items={items} />);
  return container.textContent;
}

const goOn = () => screen.queryByRole("button", { name: "先用已读的部分" }) as HTMLButtonElement | null;

it("counts the pages of a scan while the answer waits for them", () => {
  expect(show([["parsing", {}]])).toBe("扫描教材.pdf正在识别文字");
  expect(goOn()).toBeNull(); // There is nothing to go on with yet.
  const text = show([["parsing", { units_read: 1 }], ["parsing", { units_read: 7, seconds_left: 170 }]]);
  expect(text).toBe("扫描教材.pdf正在识别文字 · 7/40 页 · 还要约 3 分钟先用已读的部分");
});

it("ends the wait when the learner does not want to wait, and says so again if that failed", async () => {
  fetched.mockRejectedValueOnce(new Error("offline"));
  show([["parsing", { units_read: 7, seconds_left: 170 }]]);
  await act(async () => { fireEvent.click(goOn()!); });
  expect(goOn()).toBeEnabled();
  await act(async () => { fireEvent.click(goOn()!); });
  expect(goOn()).toBeDisabled();
  const [url, request] = fetched.mock.lastCall!;
  expect(url).toContain("/api/sessions/s%201/answer-now");
  expect(request).toMatchObject({ method: "POST" });
});

it("still says after the answer which pages it was made with", () => {
  const read = "这次用了前 7 页（共 40 页），其余的在后台读，接着提问时会用上";
  expect(show([["parsing", { units_read: 4 }], ["partial", { units_read: 7 }]], false)).toBe(`扫描教材.pdf${read}`);
  const nothing = "没来得及读，这次没有用上，接着提问时会用上";
  expect(show([["partial", {}]], false)).toBe(`扫描教材.pdf${nothing}`);
  expect(goOn()).toBeNull();
  // "What does page 5 say?" needed no more.
  expect(show([["completed", { units_read: 7 }]])).toBe("扫描教材.pdf已可用于本次回答");
  expect(show([["completed", { units_read: 7 }]], false)).toBe("");
});

it("says that no text was found on the pages, and nothing about a file that is there", () => {
  const ready = { state: "ready", units_read: 40, seconds_left: null } as const;
  expect(show([["completed", { ...ready, empty: true }]], false)).toBe("扫描教材.pdf没有找到文字，只能用到里面的图片。");
  expect(show([["completed", ready]], false)).toBe("");
  expect(show([["completed", ready]])).toBe("扫描教材.pdf已可用于本次回答");
});

it("gives the reason why a file could not be opened", () => {
  const locked = { state: "failed", error: "workspace_document_locked" } as const;
  expect(show([["failed", locked]], false)).toContain("密码");
});
