import { act, fireEvent, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

const api = vi.hoisted(() => ({ active: "aaaaaaaa", video: "", status: { aaaaaaaa: "ready", bbbbbbbb: "ready" } as Record<string, string>, opened: [] as string[], places: [] as unknown[] }));
const collection = () => ({
  workspace_id: "w", title: "资料组", active_material_id: api.active,
  tabs: ["aaaaaaaa", "bbbbbbbb"].map((id) => ({ material: { material_id: id, title: id, status: api.status[id], render_mode: api.video === id ? "video" : "pdf" } })),
});
const chat = vi.hoisted(() => ({ state: { sessionId: "s1" as string | null }, loadSession: vi.fn(), configureSession: vi.fn(), newSession: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/features/chat/ChatStateAdapter", () => ({ useChatStateAdapter: () => chat }));
vi.mock("@/lib/reading-workspace-api", () => ({
  getReadingWorkspace: vi.fn(async () => ({ workspace: collection() })),
  listReadingConversations: vi.fn(async () => []),
  activateReadingMaterial: vi.fn(async (_id: string, material: string) => { api.active = material; return collection(); }),
}));
vi.mock("@/lib/reading-api", () => ({
  getMaterial: vi.fn(async (id: string) => { api.opened.push(id); return { material_id: id, revision: 1, unit: "page", outline: [] }; }),
  listAnnotations: vi.fn(async () => []),
  listBookmarks: vi.fn(async () => []),
  saveReadingPosition: vi.fn(async (...place: unknown[]) => void api.places.push(place)),
}));

import { ReadingProvider, useReading } from "@/context/ReadingContext";
import { useReadingWorkspace } from "@/components/reading/workspace/useReadingWorkspace";
import { getReadingWorkspace } from "@/lib/reading-workspace-api";

const open = async () => {
  const view = renderHook(() => ({ page: useReadingWorkspace("w", "s1"), reader: useReading() }), {
    wrapper: ({ children }: { children: ReactNode }) => <ReadingProvider>{children}</ReadingProvider>,
  });
  await waitFor(() => expect(view.result.current.page.workspace).not.toBeNull());
  return view;
};

beforeEach(() => {
  api.active = "aaaaaaaa";
  api.video = "";
  api.status = { aaaaaaaa: "ready", bbbbbbbb: "ready" };
  api.opened = [];
  api.places = [];
});

it("goes on in the same conversation when the reader opens another document itself", async () => {
  const { result } = await open();
  await waitFor(() => expect(result.current.page.submissionBlocked).toBe(""));
  // Back and forward, or a citation: the reader asks its context, not the tabs.
  await act(async () => void (await result.current.reader.openMaterial("bbbbbbbb")));
  await waitFor(() => expect(result.current.page.workspace?.active_material_id).toBe("bbbbbbbb"));
  expect(result.current.page.submissionBlocked).toBe("");
  expect(result.current.page.material?.material_id).toBe("bbbbbbbb");
  expect(api.opened).toEqual(["aaaaaaaa", "bbbbbbbb"]);
});

it("leaves the open document alone while another one is prepared", async () => {
  api.status.bbbbbbbb = "processing";
  const { result } = await open();
  await waitFor(() => expect(result.current.page.material?.material_id).toBe("aaaaaaaa"));
  const shown = result.current.page.material;
  for (let look = 0; look < 3; look += 1) await act(async () => void (await result.current.page.refresh()));
  expect(result.current.page.material).toBe(shown);
  expect(api.opened).toEqual(["aaaaaaaa"]);
});

it("shows the conversation and says why nothing can be sent when a document failed", async () => {
  api.status.aaaaaaaa = "failed";
  const { result } = await open();
  await waitFor(() => expect(result.current.page.submissionBlocked).toBe("failed"));
  api.status.aaaaaaaa = "ready";
  await act(async () => void (await result.current.page.refresh()));
  await waitFor(() => expect(result.current.page.submissionBlocked).toBe(""));
});

it("does not go back to the document the learner just left when an older list arrives", async () => {
  const { result } = await open();
  await waitFor(() => expect(result.current.page.submissionBlocked).toBe(""));
  let answer = () => {};
  const older = { workspace: collection() } as unknown as Awaited<ReturnType<typeof getReadingWorkspace>>;
  vi.mocked(getReadingWorkspace).mockImplementationOnce(() => new Promise((resolve) => { answer = () => resolve(older); }));
  const looking = result.current.page.refresh();
  await act(async () => void (await result.current.page.switchMaterial(collection().tabs[1].material as never)));
  await act(async () => { answer(); await looking; });
  expect(result.current.page.workspace?.active_material_id).toBe("bbbbbbbb");
});

it("opens a cited document at the cited page while a video is on screen", async () => {
  api.video = "aaaaaaaa";
  const { result } = await open();
  await waitFor(() => expect(result.current.page.submissionBlocked).toBe(""));
  const link = document.body.appendChild(document.createElement("a"));
  link.setAttribute("href", "#dt-material-aaaaaaaa-locator-6");
  fireEvent.click(link);
  expect(api.places).toEqual([]);
  link.setAttribute("href", "#dt-material-bbbbbbbb-locator-6");
  await act(async () => void fireEvent.click(link));
  await waitFor(() => expect(result.current.page.workspace?.active_material_id).toBe("bbbbbbbb"));
  expect(api.places).toEqual([["bbbbbbbb", { locator: 6, source_anchor: "" }]]);
  link.remove();
});
