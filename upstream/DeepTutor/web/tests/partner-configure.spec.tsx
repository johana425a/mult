import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import PartnerConfigure from "@/components/partners/PartnerConfigure";
import { initI18n } from "@/i18n/init";
import type { PartnerInfo } from "@/lib/partners-api";

initI18n("en");
const api = vi.hoisted(() => ({ soul: vi.fn(), save: vi.fn(), tools: vi.fn(), assets: vi.fn(), update: vi.fn() }));
vi.mock("@/lib/partners-api", async (original) => ({
  ...(await original<typeof import("@/lib/partners-api")>()),
  getPartnerSoul: api.soul,
  savePartnerSoul: api.save,
  getToolOptions: api.tools,
  getPartnerAssets: api.assets,
  updatePartner: api.update,
}));
vi.mock("@/lib/llm-options", async (original) => ({
  ...(await original<object>()),
  listLLMOptions: async () => ({ options: [], active: null }),
}));
vi.mock("@/components/partners/PartnerWorkspacePicker", () => ({ default: () => null }));

const partner = { partner_id: "p1", name: "Ada", language: "en" } as PartnerInfo;
const section = (title: string) => within(screen.getByRole("heading", { name: title }).closest("section")!);

beforeEach(() => {
  vi.clearAllMocks();
  api.soul.mockResolvedValue("# Ada\n\nPatient and exact.");
  api.save.mockResolvedValue(undefined);
  api.tools.mockResolvedValue({ tools: [], builtin_tools: [], mcp_tools: [] });
  api.assets.mockResolvedValue({ knowledge_bases: [], skills: [], notebooks: [] });
});

it("does not offer an empty character for one that could not be read", async () => {
  // It used to stand there as an empty text, and saving it wiped the partner's.
  api.soul.mockRejectedValueOnce(new Error("busy"));
  render(<PartnerConfigure partner={partner} onToast={vi.fn()} onUpdated={vi.fn()} />);
  const again = await section("Soul").findByRole("button", { name: "Try again" });
  const save = section("Soul").getByRole("button", { name: "Save" });
  expect(section("Soul").queryByRole("textbox")).toBeNull();
  expect(save).toBeDisabled();
  await act(async () => void fireEvent.click(again));
  await waitFor(() => expect(section("Soul").getByRole("textbox")).toHaveValue("# Ada\n\nPatient and exact."));
  await act(async () => void fireEvent.click(save));
  expect(api.save).toHaveBeenCalledWith("p1", "# Ada\n\nPatient and exact.");
});

it("says when the tools or the library could not be read", async () => {
  api.tools.mockRejectedValue(new Error("busy"));
  api.assets.mockRejectedValue(new Error("busy"));
  render(<PartnerConfigure partner={partner} onToast={vi.fn()} onUpdated={vi.fn()} />);
  expect(await section("Tools").findByRole("alert")).toBeTruthy();
  expect(section("Tools").getByRole("button", { name: "Save" })).toBeDisabled();
  expect(await section("Library").findByRole("alert")).toBeTruthy();
  expect(section("Library").queryByText(/Nothing assigned yet/)).toBeNull();
});

it("keeps the language a partner answers in", async () => {
  // Chinese was shown as English, and saving a new name made it English.
  api.update.mockResolvedValue({});
  render(<PartnerConfigure partner={{ ...partner, language: "zh" }} onToast={vi.fn()} onUpdated={vi.fn()} />);
  expect(screen.getByRole("option", { name: "中文" })).toHaveProperty("selected", true);
  await act(async () => void fireEvent.click(section("Identity").getByRole("button", { name: "Save" })));
  expect(api.update).toHaveBeenCalledWith("p1", expect.objectContaining({ language: "zh" }));
});
