import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ConfirmHost from "@/components/common/ConfirmHost";
import PersonasSection from "@/components/space/PersonasSection";
import SkillsSection from "@/components/space/SkillsSection";
import { initI18n } from "@/i18n/init";

/**
 * The windows in which an answer style or a skill is written. Text that could
 * not be read used to stand there as an empty text, and saving it wiped the
 * file; closing the window threw away what had been written.
 */
initI18n("en");

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/space/skills",
  useSearchParams: () => new URLSearchParams(),
}));
const api = vi.hoisted(() => ({ get: vi.fn(), update: vi.fn(), create: vi.fn() }));
const rows = ["patient", "strict"].map((name) => ({ name, description: `${name} one`, tags: [], read_only: false }));
vi.mock("@/lib/personas-api", () => ({
  listPersonas: async () => rows,
  getPersona: api.get,
  updatePersona: api.update,
  createPersona: api.create,
  deletePersona: vi.fn(),
}));
vi.mock("@/lib/skills-api", async (original) => ({
  ...(await original<typeof import("@/lib/skills-api")>()),
  listSkills: async () => rows,
  listSkillTags: async () => [],
  getSkill: api.get,
  updateSkill: api.update,
  createSkill: api.create,
}));

const text = (name: string) => ({ ...rows.find((row) => row.name === name)!, content: `# ${name}\n\nExplain slowly.` });
const body = () => document.querySelector<HTMLTextAreaElement>("textarea");
const edit = async (index: number) => {
  const buttons = await screen.findAllByRole("button", { name: "Edit" });
  await act(async () => void fireEvent.click(buttons[index]));
};
const escape = () => act(async () => void fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" }));

beforeEach(() => {
  api.get.mockReset().mockImplementation(async (name: string) => text(name));
  api.update.mockReset().mockResolvedValue({});
  api.create.mockReset().mockResolvedValue({});
});

describe.each([
  ["answer styles", PersonasSection],
  ["skills", SkillsSection],
])("%s", (_kind, Section) => {
  const open = () => render(<><Section /><ConfirmHost /></>);

  it("does not offer an empty text for one that could not be read", async () => {
    api.get.mockRejectedValue(new Error("busy"));
    open();
    await edit(0);
    expect(body()).toBeNull();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(document.querySelector("div[role=alert]")?.textContent).toMatch(/didn.t finish/);
  });

  it("shows the one that was chosen last", async () => {
    const answers: Record<string, () => void> = {};
    api.get.mockImplementation((name: string) => new Promise((done) => { answers[name] = () => done(text(name)); }));
    open();
    await edit(0);
    await edit(1);
    await act(async () => answers.strict());
    await waitFor(() => expect(body()?.value).toContain("strict"));
    await act(async () => answers.patient());
    expect(body()?.value).toContain("strict");
  });

  it("asks before it throws away what was written", async () => {
    open();
    await edit(0);
    await waitFor(() => expect(body()).not.toBeNull());
    fireEvent.change(body()!, { target: { value: "Three hours of work" } });
    await escape();
    expect(await screen.findByText("Discard your changes?")).toBeTruthy();
    await escape();
    await waitFor(() => expect(screen.queryByText("Discard your changes?")).toBeNull());
    expect(body()?.value).toBe("Three hours of work");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
    await waitFor(() => expect(body()).toBeNull());
    expect(api.update).not.toHaveBeenCalled();
  });

  it("closes with Escape when nothing was changed", async () => {
    open();
    await edit(0);
    await waitFor(() => expect(body()).not.toBeNull());
    await escape();
    await waitFor(() => expect(body()).toBeNull());
    fireEvent.click(screen.getByText("patient one"));
    expect(await screen.findByRole("dialog")).toBeTruthy();
    await escape();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
