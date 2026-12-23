import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { ProvidersWorkspace } from "@/components/settings/ProvidersWorkspace";
import { SettingsProvider, defaultCatalog, useSettings, type Catalog } from "@/features/settings/store/SettingsStore";
import { providerMatches } from "@/lib/provider-search";
import { providerAddress } from "@/lib/provider-address";

const mocks = vi.hoisted(() => ({ fetch: vi.fn(), router: { push: vi.fn() } }));
vi.mock("@/lib/api", () => ({
  apiUrl: (url: string) => url,
  apiFetch: (...args: unknown[]) => mocks.fetch(...args),
}));
vi.mock("next/navigation", () => ({ useRouter: () => mocks.router }));
function translate(key: string, args?: Record<string, unknown>) {
  return key.replace(/{{(\w+)}}/g, (_, name) => String(args?.[name] ?? name));
}
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: translate }) }));
const shell = {
  codeBlockTheme: "github", codeBlockShowLineNumbers: true, codeBlockWrapLongLines: false,
  setCodeBlockTheme: vi.fn(), setCodeBlockShowLineNumbers: vi.fn(), setCodeBlockWrapLongLines: vi.fn(),
};
vi.mock("@/context/AppShellContext", () => ({ useAppShell: () => shell }));
vi.mock("@/lib/llm-options", () => ({ invalidateLLMOptionsCache: vi.fn() }));
vi.mock("@/components/settings/CodexOAuthCard", () => ({ CodexOAuthCard: () => null }));
vi.mock("@/components/settings/CodeBuddyAuthCard", () => ({ CodeBuddyAuthCard: () => null }));

class Stream {
  static latest: Stream;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  close = vi.fn();
  constructor() { Stream.latest = this; }
  emit(entry: object) { this.onmessage?.({ data: JSON.stringify(entry) }); }
}
let live: Catalog;
let saves: { profile: Catalog["services"]["llm"]["profiles"][number]; connection: { id: string }; active_model_id: string }[];
let started: Catalog[];
const reply = (payload: unknown, ok = true) => ({ ok, status: ok ? 200 : 500, json: async () => payload });

function Unsaved() {
  return <p data-testid="unsaved">{String(useSettings().hasUnsavedChanges)}</p>;
}
beforeEach(() => {
  live = defaultCatalog();
  live.connections = [{
    id: "relay", name: "Relay", provider: "custom", source_service: "llm", api_key: "***",
    base_url: "https://relay.example/v1", api_version: "",
  }];
  saves = [];
  started = [];
  window.history.replaceState(null, "", "/settings/connections?provider=connection:relay");
  vi.stubGlobal("EventSource", Stream);
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  mocks.fetch.mockReset();
  mocks.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    if (url === "/api/settings")
      return reply({
        catalog: live, ui: { theme: "snow", language: "en" }, connection_targets: [],
        providers: { llm: [{ value: "custom", label: "Custom", base_url: "" }, { value: "zhipu", label: "Zhipu AI", base_url: "https://open.example/v4" }] },
      });
    if (url === "/api/settings/draft") return reply({ draft: null });
    if (url === "/api/settings/test-provider")
      return reply({ status: "connected", models: [{ id: "small" }, { id: "large", services: ["llm"] }, { id: "vectors", services: ["embedding"] }] });
    if (url.endsWith("/start")) { started.push(body.catalog); return reply({ run_id: "run" }); }
    if (url === "/api/settings/apply/provider") {
      saves.push(body);
      live = structuredClone(live);
      live.connections = [{ ...live.connections![0], ...body.connection, api_key: "***" }];
      live.services.llm = { active_profile_id: body.profile.id, active_model_id: body.active_model_id, profiles: [body.profile] };
      return reply({ catalog: live, draft: null });
    }
    return reply({});
  });
});
async function open() {
  render(<SettingsProvider><Unsaved /><ProvidersWorkspace /></SettingsProvider>);
  await screen.findByRole("region", { name: "Provider settings" });
}
async function testConnection() {
  fireEvent.click(screen.getByRole("button", { name: "Test provider" }));
  return screen.findByRole("region", { name: "Start using a model" });
}

it("puts the test and the choice of a model right after the key", async () => {
  await open();
  const services = screen.getByText("settings.providerServices.title");
  const after = Node.DOCUMENT_POSITION_FOLLOWING;
  const test = screen.getByRole("button", { name: "Test provider" });
  expect(screen.getByLabelText("API key").compareDocumentPosition(test) & after).toBeTruthy();
  expect(test.compareDocumentPosition(services) & after).toBeTruthy();
  const choose = await testConnection();
  expect(choose.compareDocumentPosition(services) & after).toBeTruthy();
});
it("does not call a connection test an unsaved change", async () => {
  await open();
  await testConnection();
  expect(screen.getByTestId("unsaved")).toHaveTextContent("false");
  // Something the user typed still is one.
  fireEvent.change(screen.getByLabelText("Provider URL"), { target: { value: "https://other.example/v1" } });
  await waitFor(() => expect(screen.getByTestId("unsaved")).toHaveTextContent("true"));
});

it("starts using a listed model right after the test, in the same place", async () => {
  await open();
  const step = await testConnection();
  const field = within(step).getByRole("combobox", { name: "Model" });
  fireEvent.focus(field);
  fireEvent.click(field);
  // Only models that can hold a conversation are offered, in order of their names.
  expect(within(step).getAllByRole("option").map((option) => option.textContent)).toEqual(["large", "small"]);
  fireEvent.change(field, { target: { value: "large" } });
  await act(async () => { fireEvent.click(within(step).getByRole("button", { name: "Use this model" })); });
  expect(started[0].services.llm.profiles.at(-1)?.models[0].model).toBe("large");
  expect(saves).toHaveLength(0);
  await act(async () => { Stream.latest.emit({ type: "completed", message: "OK" }); });
  await within(step).findByText("large is now your default model.");
  expect(saves).toHaveLength(1);
  expect(saves[0].connection.id).toBe("relay");
  expect(saves[0].profile.provider_ref?.connection_id).toBe("relay");
  expect(saves[0].active_model_id).toBe(saves[0].profile.models[0].id);
  expect(screen.getByTestId("unsaved")).toHaveTextContent("false");
  expect(within(step).getByRole("link", { name: "Start a conversation" }).getAttribute("href")).toBe("/chat");
  expect(within(step).getByRole("link", { name: "Adjust this model" }).getAttribute("href")).toBe(`/settings/llm?profile=${saves[0].profile.id}`);
});

it("changes nothing when the chosen model does not answer", async () => {
  await open();
  const step = await testConnection();
  fireEvent.change(within(step).getByRole("combobox", { name: "Model" }), { target: { value: "small" } });
  await act(async () => { fireEvent.click(within(step).getByRole("button", { name: "Use this model" })); });
  await act(async () => { Stream.latest.emit({ type: "failed", message: "HTTP 401" }); });
  expect(within(step).getByText(/This model did not answer, so nothing was changed\./)).toBeTruthy();
  expect(saves).toHaveLength(0);
  expect(screen.getByTestId("unsaved")).toHaveTextContent("false");
  expect(within(step).getByRole("button", { name: "Use this model" })).toHaveProperty("disabled", false);
});

it("opens the list of services directly and completes a typed address", async () => {
  window.history.replaceState(null, "", "/settings/connections?add=1");
  render(<SettingsProvider><ProvidersWorkspace /></SettingsProvider>);
  const panel = await screen.findByRole("region", { name: "Add provider" });
  fireEvent.change(within(panel).getByRole("searchbox"), { target: { value: "智谱" } });
  expect(within(panel).getAllByRole("radio").map((item) => item.getAttribute("value"))).toEqual(["zhipu"]);
  fireEvent.change(within(panel).getByRole("searchbox"), { target: { value: "" } });
  fireEvent.click(within(panel).getByRole("radio", { name: "Custom" }));
  const next = within(panel).getByRole("button", { name: "Continue" });
  expect(next).toHaveProperty("disabled", true);
  expect(within(panel).getByText("Enter the address to continue.")).toBeTruthy();
  fireEvent.change(within(panel).getByLabelText("Provider URL"), { target: { value: "api.example.com/v1" } });
  expect(within(panel).getByText("Will connect to https://api.example.com/v1")).toBeTruthy();
  expect(next).toHaveProperty("disabled", false);
  fireEvent.click(next);
  await screen.findByRole("region", { name: "Provider settings" });
  expect(screen.getByLabelText("Provider URL")).toHaveProperty("value", "https://api.example.com/v1");
  expect(screen.getByRole("heading", { name: "example.com" })).toBeTruthy();
  // The list does not open again now that there is one more provider.
  expect(screen.queryByRole("region", { name: "Add provider" })).toBeNull();
});

it.each([
  ["https://api.example.com/v1", "https://api.example.com/v1"],
  ["api.example.com/v1", "https://api.example.com/v1"],
  ["localhost:11434", "http://localhost:11434"],
  ["127.0.0.1:1234/v1", "http://127.0.0.1:1234/v1"],
  ["192.168.1.20:8000", "http://192.168.1.20:8000"],
  ["my-server:8000/v1", "http://my-server:8000/v1"],
  ["api", null],
  ["", null],
  ["ftp://example.com", null],
  ["https://user:secret@example.com", null],
  ["example .com", null],
])("reads the address %s", (typed, address) => {
  expect(providerAddress(typed)).toBe(address);
});

it.each([
  ["智谱", "zhipu"], ["通义", "dashscope"], ["千问", "dashscope"], ["豆包", "volcengine"], ["火山 引擎", "volcengine"],
  ["月之暗面", "moonshot"], ["百度", "qianfan"], ["千帆", "qianfan"], ["硅基流动", "siliconflow"], ["博查", "bocha"],
  ["混元", "hunyuan"], ["kimi", "moonshot"], ["claude", "anthropic"], ["阶跃", "stepfun"], ["小米", "xiaomi_mimo"],
])("finds a service by the name %s", (query, provider) => {
  expect(providerMatches(query, provider, provider)).toBe(true);
  expect(providerMatches(query, "cerebras", "Cerebras")).toBe(false);
});
