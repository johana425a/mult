import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import CliAppsSection from "@/components/cli-apps/CliAppsSection";
import SpaceDashboard from "@/components/space/SpaceDashboard";
import { initI18n } from "@/i18n/init";

initI18n("zh");

// No command line tool can be installed on Windows (ADR 0034). The backend says
// so; the learning space leaves the entry out, and the page itself says why.
const installed = {
  id: "blender", display_name: "Blender", tool_name: "cli_blender", granted: true, enabled: true,
};
let answer: Record<string, unknown>;

beforeEach(() => {
  answer = { apps: [], access: { unrestricted: true, exec_denied: false }, can_install: false };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input instanceof Request ? input.url : input);
    return Response.json(url.includes("/cli-apps/apps") ? answer : {});
  }));
});

afterEach(() => vi.unstubAllGlobals());

/** Every answer has arrived and is on the screen. */
const settled = () => act(async () => {
  await new Promise(resolve => setTimeout(resolve, 20));
});

it("offers the tools in the learning space only where they can be installed", async () => {
  const page = render(<SpaceDashboard />);
  await settled();
  expect(screen.getByText("MCP 服务")).toBeInTheDocument();
  expect(screen.queryByText("命令行工具")).toBeNull();
  page.unmount();

  answer = { ...answer, can_install: true };
  render(<SpaceDashboard />);
  expect(await screen.findByText("命令行工具")).toBeInTheDocument();
});

it("keeps the entry while a tool is still there to be removed", async () => {
  answer = { ...answer, apps: [installed] };
  render(<SpaceDashboard />);
  expect(await screen.findByText("命令行工具")).toBeInTheDocument();
});

it("says why there is nothing to install, instead of a store that fails", async () => {
  render(<CliAppsSection />);
  expect(await screen.findByText("Windows 上不能安装命令行工具")).toBeInTheDocument();
  expect(screen.queryByText("商店")).toBeNull();
  expect(screen.queryByText("浏览商店")).toBeNull();
  expect(screen.getByRole("link", { name: "MCP 服务" })).toHaveAttribute("href", "/space/mcp");
});

it("shows what is installed, without the store", async () => {
  answer = { ...answer, apps: [installed] };
  render(<CliAppsSection />);
  expect(await screen.findByText("Blender")).toBeInTheDocument();
  expect(screen.queryByText("商店")).toBeNull();
});
