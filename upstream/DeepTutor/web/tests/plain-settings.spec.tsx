import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import CapabilitiesSettingsPage from "@/features/settings/sections/CapabilitiesSettingsSection";
import MemorySettingsPage from "@/features/settings/sections/MemorySettingsSection";
import { ModelTestPanel } from "@/components/settings/ModelTestPanel";
import { SETTINGS_PAGE_GROUPS } from "@/features/settings/navigation/settings-pages";
import { initI18n } from "@/i18n/init";
import { modelTestFingerprint, modelTestKey } from "@/lib/model-settings";

const place = vi.hoisted(() => ({ desktop: true }));
const store = vi.hoisted(() => ({ value: {} as Record<string, unknown> }));
vi.mock("@/lib/deepsteam-transport", async (original) => ({
  ...(await original<object>()),
  isDeepSteamDesktopLocation: () => place.desktop,
}));
vi.mock("@/features/settings/store/SettingsStore", () => ({ useSettings: () => store.value }));
vi.mock("next/link", () => ({
  default: ({ children, ...rest }: { children: React.ReactNode; href: string }) => <a {...rest}>{children}</a>,
}));

const memory = {
  update: { l2_budget: 10, l3_budget: 10 },
  audit: { l2_budget: 10, l3_budget: 10 },
  dedup: { iterations: 3, auto_after_update: true },
  merge: { auto_after_update: true, auto_after_audit: true, auto_after_dedup: true },
  chunking: { overlap_ratio: 0.1, boundary: "paragraph", min_chunk_chars: 400, max_chunk_chars: 4000 },
  reference: { enforce_required: true, drop_invalid_refs: true },
};
const llm = { temperature: 0.7, max_tokens: 4096 };
const capabilities = {
  chat: { temperature: 0.2, max_rounds: 8, stage_budgets: { exploring: 4000, responding: 8000 } },
  solve: { ...llm, max_rounds: 12, max_replans: 2 },
  question: { ...llm, exploring: { max_iterations: 6, tool_summarizer: { enabled: true, max_tokens: 800 } } },
  research: { ...llm, researching: { tool_timeout: 60, tool_max_retries: 2, paper_search_years_limit: 3 } },
  math_animator: llm,
  visualize: llm,
  co_writer: llm,
};

const register = vi.fn();
const pending = () => undefined;
initI18n("zh");
beforeEach(async () => {
  await i18n.changeLanguage("zh");
  place.desktop = true;
  store.value = { registerExtension: register, pendingExtensionPayload: pending, draftRevision: 0 };
  vi.stubGlobal("fetch", vi.fn(async (input: unknown) =>
    new Response(JSON.stringify(String(input).includes("memory") ? memory : capabilities))));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps two choices about memory in view and the technical values one click away", async () => {
  const { container } = render(<MemorySettingsPage />);
  const switches = await screen.findAllByRole("switch");
  const details = container.querySelector("details")!;
  expect(details.open).toBe(false);
  expect(switches.filter((node) => !details.contains(node))).toHaveLength(2);
  expect(Array.from(container.querySelectorAll("input, select")).every((node) => details.contains(node))).toBe(true);
  expect(container.textContent).not.toMatch(/chunk|slot|L2|L3|Audit|Dedup|幂等/i);
  expect(screen.getByRole("link", { name: "打开记忆" })).toHaveAttribute("href", "/memory");
});

it("shows no value on the desktop that the desktop does not use", async () => {
  render(<CapabilitiesSettingsPage />);
  // Chats run on the shared engine there, which reads neither of these.
  expect(await screen.findByText("最多修改几次计划")).toBeInTheDocument();
  expect(screen.queryByText("一次回答最多几步")).toBeNull();
  expect(screen.queryByText("一道题最多几步")).toBeNull();
  cleanup();
  place.desktop = false;
  const { container } = render(<CapabilitiesSettingsPage />);
  expect(await screen.findByText("一次回答最多几步")).toBeInTheDocument();
  expect(screen.getByText("一道题最多几步")).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/max_tokens|探索循环|agent loop/i);
});

it("lists the technical pages under Advanced", () => {
  const advanced = SETTINGS_PAGE_GROUPS.find((group) => group.label.zh === "高级")!;
  expect(advanced.keys).toEqual(["capabilities", "network", "status"]);
});

it("says where to enter a context length that no test can detect", () => {
  const model = { id: "m", name: "M", model: "mock-large" };
  const profile = { id: "p", name: "P", binding: "custom", base_url: "http://x", api_key: "k", api_version: "", models: [model] };
  const empty = { active_profile_id: null, active_model_id: null, profiles: [] };
  const others = ["task", "embedding", "search", "tts", "stt", "imagegen", "videogen"];
  const draft = {
    version: 1,
    services: {
      ...Object.fromEntries(others.map((service) => [service, empty])),
      llm: { active_profile_id: "p", active_model_id: "m", profiles: [profile] },
    },
  };
  store.value = {
    draft, testRunning: false, runDetailedTest: vi.fn(), mutateCatalog: vi.fn(),
    modelTests: {
      [modelTestKey("llm", "p", "m")]: {
        state: "success", message: "", fingerprint: modelTestFingerprint(draft as never, "llm", "p", "m"),
        context: { value: 32000, source: "default", detectedAt: "" },
      },
    },
  };
  render(<ModelTestPanel service="llm" profile={profile as never} model={model as never} />);
  expect(screen.getByText(/在上面的/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /手动填写|使用检测/ })).toBeNull();
});
