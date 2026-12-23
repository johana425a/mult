// Small things that never failed and still read wrong (ADR 0097).
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import zh from "@/locales/zh/app.json";

const words = zh as Record<string, string>;
const t = (key: string, args?: Record<string, unknown>) =>
  (words[key] ?? key).replace(/{{(\w+)}}/g, (_, name) => String(args?.[name] ?? name));
const mocks = vi.hoisted(() => ({
  drafts: vi.fn(),
  personas: vi.fn(),
  skills: vi.fn(),
  tags: vi.fn(),
  resolve: vi.fn(),
  video: vi.fn(),
}));

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t, i18n: { language: "zh-CN" } }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/lib/datetime", async (original) => ({
  ...(await original<typeof import("@/lib/datetime")>()),
  interfaceLocale: () => "zh-CN",
}));
vi.mock("@/lib/co-writer-api", async (original) => ({
  ...(await original<typeof import("@/lib/co-writer-api")>()),
  listCoWriterDocuments: mocks.drafts,
}));
vi.mock("@/lib/personas-api", async (original) => ({
  ...(await original<typeof import("@/lib/personas-api")>()),
  listPersonas: mocks.personas,
}));
vi.mock("@/lib/skills-api", async (original) => ({
  ...(await original<typeof import("@/lib/skills-api")>()),
  listSkills: mocks.skills,
  listSkillTags: mocks.tags,
}));
vi.mock("@/lib/resolved-model", async (original) => ({
  ...(await original<typeof import("@/lib/resolved-model")>()),
  resolveModel: mocks.resolve,
}));
vi.mock("@/lib/video-learning-api", () => ({
  getVideoLearningSettings: mocks.video,
  testInvidious: vi.fn(),
}));
const settingsStore = vi.hoisted(() => ({ draftRevision: 0 }));
vi.mock("@/features/settings/store/SettingsStore", () => ({
  useSettings: () => settingsStore,
}));
vi.mock("@/features/settings/store/useStagedSettings", async () => {
  const { useState } = await import("react");
  return {
    useStagedSettings: (_key: string, live: unknown) => {
      const [edited, setEdited] = useState<unknown>(null);
      return [
        edited ?? live,
        (change: (current: unknown) => unknown) =>
          setEdited((current: unknown) => change(current ?? live)),
      ];
    },
  };
});
const llm = vi.hoisted(() => ({
  options: [{ profile_id: "p", model_id: "m" }],
  activeDefault: null,
  loading: false,
}));
vi.mock("@/hooks/useLLMOptions", () => ({ useLLMOptions: () => llm }));
vi.mock("@/components/chat/home/ModelSelector", () => ({ default: () => null }));
vi.mock("@/components/space/SkillLibraryScope", () => ({
  SkillLibraryScope: () => <p>scope</p>,
}));

import CoWriterHomePage from "@/app/(workspace)/co-writer/page";
import { UnifiedModelControl } from "@/components/common/UnifiedModelControl";
import PersonasSection from "@/components/space/PersonasSection";
import SkillsSection from "@/components/space/SkillsSection";
import VideoLearningSettingsPage from "@/features/settings/sections/VideoLearningSettingsSection";
import { shownPersonaName, shownSkillTag } from "@/lib/builtin-descriptions";

beforeEach(() => {
  mocks.personas.mockResolvedValue([]);
  mocks.skills.mockResolvedValue([]);
  mocks.tags.mockResolvedValue([]);
});
afterEach(cleanup);

it("dates a draft in one sentence and shows its beginning without marks", async () => {
  mocks.drafts.mockResolvedValue([{
    id: "d",
    title: "光合作用",
    preview: "## 光反应\n**类囊体膜**上进行，见 [课本](https://example.org)",
    created_at: 1,
    updated_at: Date.now() / 1000 - 9 * 3600,
  }]);
  const { container } = render(<CoWriterHomePage />);
  await screen.findByText("光合作用");
  expect(container.textContent).toContain("更新于 9小时前");
  expect(container.textContent).toContain("类囊体膜上进行，见 课本");
  expect(container.textContent).not.toMatch(/9h|\*\*|##|https:/);
});

it("says nothing about a context size nobody told it", async () => {
  mocks.resolve.mockResolvedValue({ resolved_model: { context_window: null, reasoning_effort: null } });
  const unknown = render(<UnifiedModelControl value={null} onChange={() => {}} surface="workspace" />);
  await waitFor(() => expect(mocks.resolve).toHaveBeenCalled());
  await waitFor(() => expect(unknown.container.textContent).not.toMatch(/尚未|null|·/));
  unknown.unmount();

  mocks.resolve.mockResolvedValue({ resolved_model: { context_window: 128000, reasoning_effort: "low" } });
  render(<UnifiedModelControl value={null} onChange={() => {}} surface="workspace" />);
  expect((await screen.findByText(/128k/)).textContent).toContain(" · ");
});

it("puts the title of the skill page before its notes, and names the tags", async () => {
  mocks.tags.mockResolvedValue(["office", "我的标签"]);
  mocks.skills.mockResolvedValue([{ name: "docx", description: "", tags: ["office"], source: "builtin" }]);
  const { container } = render(<SkillsSection />);
  await screen.findByText("docx");
  const title = container.querySelector("h1, h2")!;
  for (const note of ["scope", /账号资源库|资源库/]) {
    const below = screen.getAllByText(note)[0];
    expect(title.compareDocumentPosition(below) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }
  expect(screen.getAllByText(/办公文档/).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/我的标签/).length).toBeGreaterThan(0);
  expect(screen.queryByText("office")).toBeNull();
});

it("shows a built-in persona by what it is and a learner's own by its name", async () => {
  mocks.personas.mockResolvedValue([
    { name: "peer", description: "", source: "builtin", read_only: true },
    { name: "my-coach", description: "", source: "user", read_only: false },
  ]);
  const { container } = render(<PersonasSection />);
  await within(container).findByText("学习伙伴");
  expect(within(container).getByText("my-coach")).toBeTruthy();
  expect(within(container).queryByText("peer")).toBeNull();
});

it("never mistakes a learner's own word for a built-in one", () => {
  expect(shownPersonaName("constructor", t)).toBe("constructor");
  expect(shownSkillTag("toString", t)).toBe("toString");
});

it("asks for a video server only from someone who uses one", async () => {
  const saved = (api_base_url: string) => ({
    version: 1,
    default_provider: "youtube",
    youtube: { transcript_provider: "youtube_transcript_api" },
    invidious: { api_base_url, public_base_url: "" },
  });
  mocks.video.mockResolvedValue(saved(""));
  const first = render(<VideoLearningSettingsPage />);
  const own = await screen.findByRole("button", { name: /Invidious/ });
  expect(screen.queryByRole("textbox")).toBeNull();
  fireEvent.click(own);
  expect(screen.getAllByRole("textbox")).toHaveLength(2);
  first.unmount();

  // An address that is in use stays in sight, whatever plays by default.
  mocks.video.mockResolvedValue(saved("https://video.example"));
  render(<VideoLearningSettingsPage />);
  expect(await screen.findByDisplayValue("https://video.example")).toBeTruthy();
});
