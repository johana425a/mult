import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkspaceMaterialPicker } from "@/components/education/WorkspaceMaterialPicker";
import { deepsteamServiceFetch } from "@/lib/deepsteam-api";
import zh from "@/locales/zh/standalone.json";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "zh" } }),
}));
vi.mock("@/lib/deepsteam-api", async (original) => ({
  ...(await original<typeof import("@/lib/deepsteam-api")>()),
  deepsteamServiceFetch: vi.fn(),
}));

let asked: { url: string; body: Record<string, unknown> }[] = [];

beforeAll(async () => {
  await i18n.init({ lng: "zh", resources: { zh: { deepsteam: zh } }, ns: ["deepsteam"], keySeparator: false, nsSeparator: false });
});
beforeEach(() => {
  asked = [];
  vi.mocked(deepsteamServiceFetch).mockImplementation(async (url, options) => {
    asked.push({ url: String(url), body: JSON.parse(String(options?.body)) });
    return new Response(JSON.stringify(String(url).endsWith("/select-range") ? { id: "m2" } : {
      ok: true, status: "ready", text: "细胞呼吸分解有机物。", next_cursor: null, truncated: false,
      document: { sha256: "abc" }, units: Array.from({ length: 24 }, (_, index) => ({ locator: { paragraph: index + 1 } })),
    }), { status: 200, headers: { "content-type": "application/json" } });
  });
});

describe("reading range of a lesson", () => {
  it("shows what the lesson takes when the learner changes nothing", async () => {
    render(<WorkspaceMaterialPicker workspaceId="" materialId="m1" onSelected={vi.fn()} onCancel={vi.fn()} />);
    await screen.findByText(/第 1–24 段/);
    // An upload is stored with 40 units; the panel used to show ten and called them the whole lesson.
    expect(asked[0].body.max_units).toBe(40);
    expect(screen.getByLabelText("读取范围")).toHaveValue("40");
    expect(screen.getByText(/点“使用当前阅读范围”后，课堂只使用这里显示的内容。/)).toBeInTheDocument();
  });

  it("selects exactly the range on screen", async () => {
    const selected = vi.fn();
    render(<WorkspaceMaterialPicker workspaceId="" materialId="m1" onSelected={selected} onCancel={vi.fn()} />);
    await screen.findByText(/第 1–24 段/);
    fireEvent.change(screen.getByLabelText("读取范围"), { target: { value: "5" } });
    await waitFor(() => expect(asked[asked.length - 1].body.max_units).toBe(5));
    await waitFor(() => expect(screen.getByRole("button", { name: "使用当前阅读范围" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "使用当前阅读范围" }));
    await waitFor(() => expect(selected).toHaveBeenCalledWith("m2"));
    expect(asked[asked.length - 1]).toMatchObject({ url: expect.stringContaining("/materials/m1/select-range"), body: { max_units: 5, cursor: null } });
  });
});
