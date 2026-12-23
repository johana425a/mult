import React from "react";
import { act, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, beforeEach, expect, it, vi } from "vitest";

import { ModelSetupStatus } from "@/components/education/ModelSetupStatus";
import { ModelConnectionChip } from "@/components/education/ModelConnectionChip";
import { deepsteamRequest } from "@/lib/deepsteam-api";
import { invalidateLLMOptionsCache } from "@/lib/llm-options";
import en from "@/locales/en/standalone.json";

vi.mock("@/lib/deepsteam-api", async (original) => ({
  ...(await original<object>()),
  deepsteamRequest: vi.fn(),
}));

const connection = (model: string) => ({
  selection: "native", provider: "custom", provider_label: "Custom", model, route: "native",
  text: { verified: false }, vision: { verified: false }, available: true,
  targets: { learning: "selected", classroom: "selected" }, narration: { enabled: false },
});

beforeAll(() => i18n.init({ lng: "en", ns: ["deepsteam"], keySeparator: false, resources: { en: { deepsteam: en } } }));
beforeEach(() => vi.mocked(deepsteamRequest).mockResolvedValue(connection("first")));

it("names the new default as soon as it is applied, in the page and in the sidebar alike", async () => {
  render(<><ModelSetupStatus service="llm" /><ModelConnectionChip /></>);
  const page = await screen.findByLabelText("Current model connection");
  const sidebar = await screen.findByRole("link", { name: /first/ });
  expect(page).toHaveTextContent("first");
  vi.mocked(deepsteamRequest).mockResolvedValue(connection("second"));
  await act(async () => invalidateLLMOptionsCache());
  expect(page).toHaveTextContent("second");
  expect(sidebar).toHaveTextContent("second");
  expect(screen.queryByText(/first/)).toBeNull();
});
