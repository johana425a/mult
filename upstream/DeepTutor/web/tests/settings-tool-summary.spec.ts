import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { toolSummary } from "@/features/settings/sections/ToolsSettingsSection";
import { SESSION_TITLE_MAX } from "@/lib/session-api";

const t = (key: string) => (key === "Preparing a question" ? "准备题目" : key);
const quiz = { name: "mastery_quiz", description: "Pose a question for a MEMORY objective." };

describe("tool summary in settings", () => {
  it("does not print the model's English instructions on a Chinese page", () => {
    expect(toolSummary(quiz, { short_description: "" }, "zh", t)).toBe("准备题目");
    expect(toolSummary(quiz, { short_description: "出一道题。" }, "zh", t)).toBe("出一道题。");
    expect(toolSummary(quiz, { short_description: "" }, "en", t)).toBe(quiz.description);
    expect(toolSummary({ ...quiz, name: "new_tool" }, { short_description: "" }, "zh", t)).toBe(
      quiz.description,
    );
    const quoting = { ...quiz, description: "Pose one practice question. Use this for 变式题 or 再练一道." };
    expect(toolSummary(quoting, { short_description: "" }, "zh", t)).toBe("准备题目");
  });
});

it("a title field stops where the server would refuse", () => {
  const router = readFileSync(
    path.join(process.cwd(), "../deeptutor/api/routers/sessions.py"),
    "utf8",
  );
  const limit = /class SessionRenameRequest[\s\S]*?max_length=(\d+)/.exec(router)?.[1];
  expect(SESSION_TITLE_MAX).toBe(Number(limit));
});
