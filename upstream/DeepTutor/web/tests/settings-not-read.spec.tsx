import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import MemoryRunPanel from "@/components/memory/MemoryRunPanel";
import LearnerProfileSettings from "@/features/settings/sections/LearnerProfileSettingsSection";
import VideoLearningSettings from "@/features/settings/sections/VideoLearningSettingsSection";
import { initI18n } from "@/i18n/init";

/**
 * Settings that could not be read used to stand there as the defaults, and
 * applying one change stored all of them.
 */
initI18n("en");
const net = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiUrl: (path: string) => path, apiFetch: net.fetch }));
vi.mock("@/features/settings/store/SettingsStore", () => {
  const store = { draftRevision: 0, pendingExtensionPayload: () => undefined, registerExtension: vi.fn() };
  return { useSettings: () => store };
});
vi.mock("@/lib/llm-options", async (original) => ({
  ...(await original<object>()),
  listLLMOptions: async () => ({ options: [], active: null }),
}));
const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

beforeEach(() => net.fetch.mockReset().mockImplementation(async () => answer({ detail: "busy" }, 503)));

it("does not offer the defaults for the video settings that were not read", async () => {
  render(<VideoLearningSettings />);
  const again = await screen.findByRole("button", { name: "Try again" });
  expect(screen.queryByRole("button", { name: /Native YouTube/ })).toBeNull();
  net.fetch.mockImplementation(async () =>
    answer({
      version: 1, default_provider: "invidious", youtube: { transcript_provider: "none" },
      invidious: { api_base_url: "http://nas:3000", public_base_url: "" },
    }));
  await act(async () => void fireEvent.click(again));
  expect(await screen.findByDisplayValue("http://nas:3000")).toBeTruthy();
});

it("does not take a learner profile for empty that was not read", async () => {
  render(<LearnerProfileSettings />);
  const again = await screen.findByRole("button", { name: "Try again" });
  expect(screen.getByLabelText("Curriculum")).toBeDisabled();
  net.fetch.mockImplementation(async () => answer({ learner_profile: { curriculum: "Biochemistry" } }));
  await act(async () => void fireEvent.click(again));
  expect(await screen.findByDisplayValue("Biochemistry")).toBeEnabled();
});

it("keeps the memory page when its settings cannot be read", async () => {
  render(<MemoryRunPanel layer="L2" docKey="chat" editing={false} onRunningChange={vi.fn()} onRunComplete={vi.fn()} onDocUpdated={vi.fn()} />);
  await act(async () => {});
  await act(async () => {});
  expect(document.body.textContent).not.toBe("");
});
