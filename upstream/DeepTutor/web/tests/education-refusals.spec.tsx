import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { EducationStudio } from "@/components/education/EducationStudio";
import { deepsteamServiceFetch } from "@/lib/deepsteam-api";
import zh from "@/locales/zh/standalone.json";

const page = vi.hoisted(() => ({ language: "zh" }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: page }),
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
vi.mock("@/components/education/WorkspaceMaterialPicker", () => ({ WorkspaceMaterialPicker: () => null }));
vi.mock("@/hooks/useLLMOptions", () => ({ useLLMOptions: () => ({ options: [{ profile_id: "p", model_id: "m" }], loading: false, error: "" }) }));
vi.mock("@/hooks/useSurfaceModelSelection", () => ({
  useSurfaceModelSelection: () => [{ profile_id: "p", model_id: "m" }, vi.fn()],
}));

const material = { id: "m1", title: "细胞讲义", filename: "细胞讲义.docx", char_count: 900, text_preview: "细胞膜" };
const lesson = { id: "l1", title: "细胞讲义", material_id: "m1", goal: "", status: "queued", created_at: "2026-12-22T00:00:00Z" };
let sent: Record<string, unknown>[] = [];

/** The services as the page sees them; `refuse` answers the first request for a lesson. */
function services(refuse: unknown) {
  sent = [];
  vi.mocked(deepsteamServiceFetch).mockImplementation(async (url, options) => {
    const path = String(url);
    if (path.endsWith("/lessons") && options?.method === "POST") {
      sent.push(JSON.parse(String(options.body)));
      if (sent.length === 1) return new Response(JSON.stringify({ detail: refuse }), { status: 409 });
      return new Response(JSON.stringify(lesson), { status: 202 });
    }
    if (path.includes("/materials")) return new Response(JSON.stringify({ items: [material] }));
    if (path.endsWith("/models/connection"))
      return new Response(JSON.stringify({ selection: "native", targets: { classroom: "selected" }, available: true }));
    if (path.endsWith("/settings")) return new Response(JSON.stringify({ connection_mode: "native" }));
    if (path.includes("/material-config")) return new Response(JSON.stringify({ max_bytes: 1e8 }));
    return new Response(JSON.stringify({ items: [] }));
  });
}

async function generate() {
  render(<EducationStudio />);
  await waitFor(() => expect(screen.getAllByText("细胞讲义").length).toBeGreaterThan(0));
  const goal = screen.getAllByRole("textbox").find((node) => node.tagName === "TEXTAREA")!;
  fireEvent.change(goal, { target: { value: "讲清细胞膜" } });
  fireEvent.submit(goal.closest("form")!);
}

describe("a lesson the service does not start", () => {
  beforeAll(() =>
    i18n.init({
      lng: "zh",
      ns: ["deepsteam"],
      keySeparator: false,
      interpolation: { escapeValue: false },
      resources: { zh: { deepsteam: zh } },
    }),
  );
  beforeEach(() => vi.clearAllMocks());

  it("says that the model cannot see the pictures and offers the text", async () => {
    services({
      code: "model_vision_not_verified",
      pictures: 3,
      message:
        "The selected model could not read a test picture, and this material has pictures. Choose a model that accepts images, or use the text only.",
    });
    await generate();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("这份资料里有 3 张图片");
    fireEvent.click(screen.getByRole("button", { name: "只用文字生成" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent.map((body) => body.pictures)).toEqual(["read", "leave_out"]);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("shows the reason itself when the service names one", async () => {
    services("The selected material was deleted. Choose another material.");
    await generate();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("所选资料已删除");
    expect(alert.querySelector("details")).toBeNull();
  });

  it("never shows an unknown error of the service raw", async () => {
    services("Traceback: KeyError 'provider'");
    await generate();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).not.toContain("Traceback");
  });

  it("opens the classroom in the language of this page", async () => {
    services("unused");
    const view = render(<EducationStudio />);
    const link = () => screen.getByRole("link", { name: "课堂中心" }).getAttribute("href");
    await waitFor(() => expect(link()).toMatch(/\/\?lang=zh$/));
    page.language = "en";
    view.rerender(<EducationStudio />);
    expect(link()).toMatch(/\/\?lang=en$/);
    page.language = "zh";
  });
});

describe("a lesson form that is not complete", () => {
  beforeEach(() => vi.clearAllMocks());

  it("says beside the button what is still missing", async () => {
    services("");
    let materials: object[] = [];
    const answer = vi.mocked(deepsteamServiceFetch).getMockImplementation()!;
    vi.mocked(deepsteamServiceFetch).mockImplementation(async (url, options) =>
      String(url).includes("/materials") ? new Response(JSON.stringify({ items: materials })) : answer(url, options),
    );
    const view = render(<EducationStudio />);
    await waitFor(() => expect(screen.getByText("请先选择一份资料。")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "生成课堂" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "从工作区选择" }));
    expect(screen.getByText("请先在上面选一个文件，再点“使用当前阅读范围”。")).toBeInTheDocument();
    view.unmount();

    materials = [material];
    render(<EducationStudio />);
    await waitFor(() => expect(screen.getByText("再写下你想学到什么，就能生成。")).toBeInTheDocument());
    const goal = screen.getAllByRole("textbox").find((node) => node.tagName === "TEXTAREA")!;
    fireEvent.change(goal, { target: { value: "讲清细胞膜" } });
    expect(screen.getByText(/^生成时使用上方选定模型/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "生成课堂" })).toBeEnabled();
  });
});

describe("the filmed example lesson", () => {
  const button = () => screen.queryByRole("button", { name: "看一段教学视频" });

  it.each([
    [{}, false],
    [{ example_video: false }, false],
    [{ example_video: true }, true],
  ])("is offered only where the program carries it: %o", async (status, offered) => {
    services("");
    const answer = vi.mocked(deepsteamServiceFetch).getMockImplementation()!;
    let asked = 0;
    vi.mocked(deepsteamServiceFetch).mockImplementation(async (url, options) => {
      if (!String(url).endsWith("/status")) return answer(url, options);
      asked += 1;
      return new Response(JSON.stringify(status));
    });
    render(<EducationStudio />);
    await waitFor(() => expect(asked).toBe(1));
    expect(screen.getByRole("button", { name: "打开示例课堂" })).toBeInTheDocument();
    if (offered) await waitFor(() => expect(button()).toBeInTheDocument());
    else {
      await waitFor(() => expect(screen.getAllByText("细胞讲义").length).toBeGreaterThan(0));
      expect(button()).toBeNull();
    }
  });
});
