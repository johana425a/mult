import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import CapabilityConfigCard from "@/components/chat/home/CapabilityConfigCard";
import QuizViewer from "@/components/quiz/QuizViewer";
import { QuizFollowupProvider } from "@/context/QuizFollowupContext";
import i18n from "i18next";
import { initI18n } from "@/i18n/init";
import type { QuizQuestion } from "@/lib/quiz-types";

initI18n("zh");
beforeEach(async () => {
  await i18n.changeLanguage("zh");
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 404 })));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("asks for no confirmation before a request can be sent", () => {
  render(<CapabilityConfigCard capability="deep_research">字段</CapabilityConfigCard>);
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  expect(screen.getByText("发送下一条消息时按这里的设置执行。")).toBeInTheDocument();
});

it("names difficulty and type of a question in the reader's language", async () => {
  const question = {
    question_id: "q_1",
    question: "糖酵解在哪里进行？",
    question_type: "choice",
    difficulty: "easy",
    options: { A: "细胞质基质", B: "线粒体" },
    correct_answer: "A",
    explanation: "",
  } as unknown as QuizQuestion;
  const { container } = render(
    <QuizFollowupProvider>
      <QuizViewer questions={[question]} />
    </QuizFollowupProvider>,
  );
  expect(await screen.findByText("糖酵解在哪里进行？")).toBeInTheDocument();
  expect(container.textContent).toContain("简单");
  expect(container.textContent).toContain("选择题");
  expect(container.textContent).not.toMatch(/\b(?:easy|choice)\b/i);
});
