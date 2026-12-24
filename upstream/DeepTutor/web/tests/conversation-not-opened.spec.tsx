// Modified for DeepSteam: a conversation that cannot be opened says why (ADR 0108).
import { cleanup, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import SessionLoadingView from "@/components/chat/home/SessionLoadingView";
import { knownReason } from "@/lib/learner-copy";
import { getSession } from "@/lib/session-api";
import zh from "@/locales/zh/standalone.json";

const refused = (detail: unknown, status = 404) =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail }), { status })));

const failure = () => getSession("unified_1").then(() => null, (error: unknown) => error);

beforeEach(async () => {
  await i18n.use(initReactI18next).init({
    lng: "zh", ns: ["app", "deepsteam"], defaultNS: "app", keySeparator: false,
    resources: { zh: { app: { Retry: "重试" }, deepsteam: zh } },
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("names the missing folder and still offers to try again", async () => {
  refused("The selected workspace folder does not exist.");
  const reason = knownReason(await failure());
  expect(reason).toMatch(/^找不到这个工作区的文件夹/);

  render(<SessionLoadingView failed reason={reason} onRetry={() => {}} />);
  expect(screen.getByText(reason)).toBeTruthy();
  expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
});

it("shows nothing raw when the service gave no reason for the reader", async () => {
  refused("KeyError: 'session_id'", 500);
  expect(knownReason(await failure())).toBe("");
  vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>Bad Gateway</html>", { status: 502 })));
  expect(knownReason(await failure())).toBe("");
});
