import i18n from "i18next";
import { afterEach, expect, it, vi } from "vitest";

import { buildChatMarkdown } from "@/lib/chat-export";
import { withLocalRoles } from "@/lib/transcript-roles";
import zh from "@/locales/zh/app.json";

const words = zh as Record<string, string>;

afterEach(() => {
  vi.restoreAllMocks();
  document.documentElement.lang = "";
});

it("shows an older transcript in the learner's language and leaves other headings", () => {
  const saved = "## User\n什么是 Km？\n\n## Assistant\n## 定义\n\nUser 是用户。";
  expect(withLocalRoles(saved, (key) => words[key])).toBe(
    "## 用户\n什么是 Km？\n\n## 助手\n## 定义\n\nUser 是用户。",
  );
});

it("exports a conversation in the learner's language", () => {
  vi.spyOn(i18n, "t").mockImplementation(((key: string) => words[key]) as never);
  document.documentElement.lang = "zh";
  const text = buildChatMarkdown(
    [
      { role: "user", content: "什么是 Km？", attachments: [{ filename: "a.pdf" }] },
      { role: "assistant", content: "半最大速率时的底物浓度。" },
    ],
    { exportedAt: new Date(2026, 8, 23, 8, 0, 0) },
  );
  expect(text).toMatch(/^# 聊天会话\n\n_导出于 2026\/9\/23 /);
  expect(text).toContain("## 用户\n\n_附件_ `a.pdf`\n\n什么是 Km？");
  expect(text).toContain("## 助手\n\n半最大速率");
});
