import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import PartnerChannels from "@/components/partners/PartnerChannels";
import { offeredEngines, type KnowledgeBase } from "@/lib/knowledge-helpers";

const fixture = vi.hoisted(() => ({ channels: {} as Record<string, unknown> }));
const t = (key: string) => key;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t, i18n: { language: "en" } }),
}));
vi.mock("@/lib/partners-api", async (original) => {
  const entry = (name: string, available: boolean) => ({
    name,
    display_name: name,
    available,
    unavailable_reason: available ? undefined : "No module named 'slack_sdk'",
    default_config: { enabled: false },
    secret_fields: [],
    json_schema: available ? { type: "object", properties: {} } : null,
  });
  return {
    ...(await original<object>()),
    getChannelSchemas: async () => ({
      channels: {
        discord: entry("discord", true),
        matrix: entry("matrix", false),
        slack: entry("slack", false),
      },
    }),
    getPartnerChannelRuntime: async () => ({ channels: {} }),
  };
});
vi.mock("@/lib/api", async (original) => ({
  ...(await original<object>()),
  apiFetch: async () =>
    new Response(JSON.stringify({ channels: fixture.channels })),
}));
afterEach(cleanup);

it("lists only the channels this build can run", async () => {
  fixture.channels = {};
  render(<PartnerChannels partnerId="p" onToast={() => {}} />);
  expect((await screen.findAllByText("discord")).length).toBeGreaterThan(0);
  expect(screen.queryByText("slack")).toBeNull();
  expect(screen.queryByText("matrix")).toBeNull();
});

it("lets an unusable channel that is still on be switched off", async () => {
  fixture.channels = { slack: { enabled: true, bot_token: "kept" } };
  render(<PartnerChannels partnerId="p" onToast={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: /slack/ }));
  expect(
    screen.getByText("This version of DeepSteam cannot use this channel."),
  ).toBeTruthy();
  // The Python error is no help to a learner.
  expect(screen.queryByText(/No module named/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Switch it off" }));
  expect(screen.queryByRole("button", { name: /slack/ })).toBeNull();
});

it("offers an engine without its package only where a library uses it", () => {
  const engines = [
    { id: "llamaindex" },
    { id: "pageindex", configured: false },
    { id: "graphrag", installed: false },
    { id: "lightrag", installed: false },
  ];
  const library = {
    name: "papers",
    statistics: { rag_provider: "lightrag" },
  } as KnowledgeBase;
  expect(offeredEngines(engines, []).map((engine) => engine.id)).toEqual([
    "llamaindex",
    "pageindex",
  ]);
  expect(offeredEngines(engines, [library]).map((engine) => engine.id)).toEqual(
    ["llamaindex", "pageindex", "lightrag"],
  );
});
