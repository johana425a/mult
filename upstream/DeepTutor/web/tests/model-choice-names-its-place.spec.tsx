import { render, screen } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, expect, it, vi } from "vitest";

import ModelSelector from "@/components/chat/home/ModelSelector";
import { initI18n } from "@/i18n/init";
import type { LLMOption } from "@/lib/llm-options";

initI18n("zh");
beforeAll(async () => {
  await i18n.changeLanguage("zh");
});

const option = {
  profile_id: "p",
  model_id: "m",
  profile_name: "OpenAI",
  model_name: "gpt-6-luna",
  provider: "openai",
} as unknown as LLMOption;
const chosen = { profile_id: "p", model_id: "m" };

function show(props: Partial<Parameters<typeof ModelSelector>[0]>) {
  return render(
    <ModelSelector
      options={[option]}
      activeDefault={chosen}
      value={chosen}
      loading={false}
      error={false}
      onChange={vi.fn()}
      {...props}
    />,
  ).container.textContent;
}

it("does not call a model chosen for a book or a lesson one of this conversation", () => {
  expect(show({})).toContain("单独选定");
  expect(screen.queryByText(/本次对话/)).toBeNull();
});

it("says in the chat that the choice holds for this conversation", () => {
  expect(show({ chosenLabel: "本次对话" })).toContain("本次对话");
});

it("still says when the default is followed", () => {
  expect(show({ value: null, chosenLabel: "本次对话" })).toContain("跟随全局默认");
});
