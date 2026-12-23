import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { VersionBadge } from "@/components/sidebar/VersionBadge";
import AboutSettingsPage from "@/features/settings/sections/AboutSettingsSection";
import {
  SETTINGS_PAGE_GROUPS,
  visibleSettingsPages,
} from "@/features/settings/navigation/settings-pages";
import { initI18n } from "@/i18n/init";

vi.mock("next/link", () => ({
  default: ({ children, prefetch: _, ...rest }: { children: React.ReactNode; prefetch?: boolean; href: string }) => (
    <a {...rest}>{children}</a>
  ),
}));

const answer = vi.fn();
initI18n("zh");
beforeEach(async () => {
  await i18n.changeLanguage("zh");
  answer.mockImplementation(
    async () =>
      new Response(
        JSON.stringify({
          deepsteam_version: "2026.12.23-r11.9super",
          engine_version: "1.6.14",
          repository: "https://example.org/deepsteam",
        }),
      ),
  );
  vi.stubGlobal("fetch", answer);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  answer.mockReset();
});

it("says in the sidebar which version is open, and leads to a page that exists", async () => {
  render(<VersionBadge />);
  const link = await screen.findByRole("link", { name: "DeepSteam r11.9 Super" });
  expect(link.textContent).toBe("r11.9 Super");
  expect(link.getAttribute("href")).toBe("/settings/about");
  const access = { resolved: true, hideAdminOnly: false } as Parameters<typeof visibleSettingsPages>[0];
  expect(visibleSettingsPages(access).map((page) => page.key)).toContain("about");
  expect(SETTINGS_PAGE_GROUPS.flatMap((group) => group.keys)).toContain("about");
});

it("keeps the name for the tooltip where the sidebar is narrow", async () => {
  render(<VersionBadge compact />);
  const link = await screen.findByRole("link", { name: "DeepSteam r11.9 Super" });
  expect(link.textContent).toBe("");
  expect(link.querySelector("svg")).toBeTruthy();
});

it("shows the version, the number for a report and where new versions are", async () => {
  render(<AboutSettingsPage />);
  expect(await screen.findByText("r11.9 Super")).toBeTruthy();
  expect(screen.getByText("2026.12.23-r11.9super")).toBeTruthy();
  expect(screen.getByText("v1.6.14")).toBeTruthy();
  const links = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
  expect(links).toEqual(["https://example.org/deepsteam/releases", "https://example.org/deepsteam"]);
  // The engine's own updates would replace DeepSteam's version of the engine.
  expect(screen.queryByRole("button")).toBeNull();
  expect(answer.mock.calls.map(([url]) => String(url)).filter((url) => url.includes("/api/system/update"))).toEqual([]);
});

it("still opens when the number cannot be read", async () => {
  answer.mockImplementation(async () => new Response("{}", { status: 500 }));
  render(
    <>
      <VersionBadge />
      <AboutSettingsPage />
    </>,
  );
  expect((await screen.findByRole("link", { name: "DeepSteam" })).getAttribute("href")).toBe("/settings/about");
  expect(screen.getAllByText("—").length).toBeGreaterThan(0);
});
