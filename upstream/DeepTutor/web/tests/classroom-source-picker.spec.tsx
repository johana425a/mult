import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";

import { EducationStudio } from "@/components/education/EducationStudio";
import { deepsteamServiceFetch } from "@/lib/deepsteam-api";
import { registerWorkspaceNavigator } from "@/lib/workspace-scope";
import zh from "@/locales/zh/standalone.json";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("next/link", () => ({
  default: ({ children, ...rest }: { children: React.ReactNode; href: string }) => <a {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/education",
}));
vi.mock("@/lib/deepsteam-api", async (original) => ({
  ...(await original<typeof import("@/lib/deepsteam-api")>()),
  deepsteamServiceFetch: vi.fn(),
}));
vi.mock("@/components/common/UnifiedModelControl", () => ({ UnifiedModelControl: () => null }));
vi.mock("@/components/common/ResolvedModelBadge", () => ({ ResolvedModelBadge: () => null }));
vi.mock("@/hooks/useLLMOptions", () => ({ useLLMOptions: () => ({ options: [], loading: false, error: "" }) }));
vi.mock("@/hooks/useSurfaceModelSelection", () => ({ useSurfaceModelSelection: () => [null, vi.fn()] }));
const known = vi.hoisted(() => ({ workspaces: [] as object[] }));
vi.mock("@/hooks/useChatWorkspaces", () => ({ useChatWorkspaces: () => ({ workspaces: known.workspaces, error: "" }) }));

const material = { id: "m1", title: "细胞讲义", filename: "细胞讲义.docx", char_count: 900 };
const cells = { workspace_id: "ws-848", display_name: "848 细胞生物学", status: "ready", archived: false };

beforeAll(() =>
  i18n.init({ lng: "zh", ns: ["deepsteam"], keySeparator: false, interpolation: { escapeValue: false }, resources: { zh: { deepsteam: zh } } }),
);
beforeEach(() => {
  window.history.replaceState(null, "", "/education");
  known.workspaces = [cells];
  vi.mocked(deepsteamServiceFetch).mockImplementation(async (url) => {
    const path = String(url);
    if (path.endsWith("/documents/list")) return new Response(JSON.stringify({ ok: true, entries: [{ path: "a.pdf", name: "第四讲.pdf", is_dir: false }] }));
    if (path.includes("/materials")) return new Response(JSON.stringify({ items: [material] }));
    if (path.endsWith("/models/connection"))
      return new Response(JSON.stringify({ selection: "native", targets: { classroom: "selected" }, available: true }));
    if (path.endsWith("/settings")) return new Response(JSON.stringify({ connection_mode: "native" }));
    return new Response(JSON.stringify({ items: [] }));
  });
});

const button = () => screen.getByRole("button", { name: "从工作区选择" });
const panel = () => screen.queryByRole("region", { name: "选择工作区资料" });
const tab = (name: string) =>
  fireEvent.click(within(screen.getByRole("navigation", { name: "互动课堂页面" })).getByRole("button", { name }));

async function studio() {
  const view = render(<EducationStudio />);
  await waitFor(() => expect(screen.getAllByText("细胞讲义").length).toBeGreaterThan(0));
  return view;
}

it("opens beside its button, closes on a second press and on another tab", async () => {
  await studio();
  fireEvent.click(button());
  expect(panel()!.closest("form")).toBe(button().closest("form"));
  expect(button()).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(button());
  expect(panel()).toBeNull();
  fireEvent.click(button());
  tab("课堂资料");
  expect(panel()).toBeNull();
  fireEvent.click(button());
  expect(panel()).not.toBeNull();
  tab("互动课堂");
  expect(panel()).toBeNull();
});

it("lets the learner choose the workspace right there and keeps what was typed", async () => {
  const went = vi.fn((path: string) => window.history.replaceState(null, "", path));
  const release = registerWorkspaceNavigator(went);
  window.history.replaceState(null, "", "/education?mastery_path=cell&objective=atp");
  const view = await studio();
  const goal = screen.getAllByRole("textbox").find((node) => node.tagName === "TEXTAREA")!;
  fireEvent.change(goal, { target: { value: "讲清细胞膜" } });
  fireEvent.click(button());
  fireEvent.click(within(panel()!).getByRole("button", { name: "848 细胞生物学" }));
  await waitFor(() => expect(went).toHaveBeenCalled());
  const target = new URL(went.mock.calls[0][0], "http://app.local");
  expect(target.pathname).toBe("/education");
  expect(Object.fromEntries(target.searchParams)).toEqual({ mastery_path: "cell", objective: "atp", dt_workspace: "ws-848" });

  // The page of another workspace is a new page.
  view.unmount();
  await studio();
  expect(screen.getByDisplayValue("讲清细胞膜")).toBeInTheDocument();
  expect(await within(panel()!).findByRole("button", { name: "第四讲.pdf" })).toBeInTheDocument();
  release();
});

it("says what a workspace is and leads to making one when there is none", async () => {
  known.workspaces = [{ ...cells, archived: true }];
  await studio();
  fireEvent.click(button());
  expect(within(panel()!).getByText(/还没有工作区/)).toBeInTheDocument();
  expect(within(panel()!).getByRole("link", { name: "新建工作区" })).toHaveAttribute("href", "/settings/workspace");
});
