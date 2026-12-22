import { act, render } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { ChatStateAdapterProvider, useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

initI18n("en");

const server = vi.hoisted(() => ({ preferences: {} as Record<string, unknown> }));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  getSession: async (id: string) => ({
    id, session_id: id, title: "Membranes", status: "idle", active_turns: [],
    preferences: structuredClone(server.preferences),
    messages: [{ id: 1, session_id: id, role: "user", content: "Teach me", events: [], created_at: 1 }],
  }),
}));

let chat: ReturnType<typeof useChatStateAdapter>;
function Conversation() {
  chat = useChatStateAdapter();
  return null;
}
const load = (id: string, revalidate = false) =>
  act(async () => { await chat.loadSession(id, { revalidate }); });
const controls = () => [chat.state.activeCapability, chat.state.knowledgeBases, chat.state.personaSelection];

beforeEach(async () => {
  server.preferences = { capability: null, knowledge_bases: ["biology"], persona: "" };
  render(<ChatStateAdapterProvider><Conversation /></ChatStateAdapterProvider>);
  await load("s1");
});

it("keeps the mode and the material chosen for the next message when the conversation is opened again", async () => {
  act(() => { chat.setCapability("deep_question"); chat.setKBs(["biology", "chemistry"]); });
  await load("s2");
  expect(controls()).toEqual([null, ["biology"], ""]);

  // Untouched controls still take what another window saved.
  server.preferences = { capability: null, knowledge_bases: ["biology"], persona: "strict" };
  await load("s1");
  expect(controls()).toEqual(["deep_question", ["biology", "chemistry"], "strict"]);
  await load("s1", true);
  expect(controls()).toEqual(["deep_question", ["biology", "chemistry"], "strict"]);
});

it("takes the controls of the server where the learner changed nothing", async () => {
  // Chosen and taken back is no change.
  act(() => { chat.setKBs([]); });
  act(() => { chat.setKBs(["biology"]); });
  server.preferences = { capability: "visualize", knowledge_bases: ["physics"], persona: "" };
  await load("s1", true);
  expect(controls()).toEqual(["visualize", ["physics"], ""]);
});

it("leaves the controls of a study workspace to the server", async () => {
  act(() => { chat.configureSession({ workspaceMode: "mastery_path", capability: "mastery_path" }, "s1"); });
  await load("s1");
  expect(controls()).toEqual([null, ["biology"], ""]);
});
