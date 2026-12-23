import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ChatMessageList } from "@/features/chat/messages";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

initI18n("zh");
afterEach(cleanup);

const quiz = (content: string) => ({
  id: 2,
  role: "assistant",
  content,
  capability: "deep_question",
  events: [
    {
      type: "result",
      content: "",
      metadata: {
        summary: {
          results: [
            {
              qa_pair: {
                question_id: "q_1",
                question: "Km 是什么？",
                question_type: "choice",
                options: { A: "底物浓度", B: "速度" },
                correct_answer: "A",
                explanation: "速度达到一半时的底物浓度。",
              },
            },
          ],
        },
      },
    },
  ],
});

async function copied(message: object) {
  const copy = vi.fn(async (_text: string) => undefined);
  render(
    <ChatMessageList
      messages={[{ id: 1, role: "user", content: "出一道题" }, message] as unknown as MessageItem[]}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={copy}
      onRegenerateMessage={async () => undefined}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "复制" }));
  await waitFor(() => expect(copy).toHaveBeenCalledTimes(1));
  await screen.findByRole("button", { name: "已复制" });
  return copy.mock.calls[0][0];
}

it("copies the questions of a quiz with the sentence beside them", async () => {
  const text = await copied(quiz("题目出好了。"));
  for (const part of ["题目出好了。", "Km 是什么？", "A. 底物浓度", "速度达到一半时的底物浓度。"])
    expect(text).toContain(part);
});

it("offers to copy a message that is only a card", async () => {
  expect(await copied(quiz(""))).toContain("Km 是什么？");
});

it("copies an ordinary answer as it is written", async () => {
  expect(await copied({ id: 2, role: "assistant", content: "**Km** 是底物浓度。" })).toBe("**Km** 是底物浓度。");
});
