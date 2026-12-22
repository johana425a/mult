import { readFileSync } from "node:fs";
import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";

import AssistantResponse from "@/components/common/AssistantResponse";

afterEach(cleanup);

/** The rule of globals.css that keeps the line breaks of an answer. */
function lineBreakSelector(): string {
  const css = readFileSync("app/globals.css", "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const rule = css.match(/([^{}]+)\{\s*white-space-collapse: preserve-breaks;\s*\}/);
  return rule![1].replace(/\s+/g, " ").trim();
}

it("keeps the single line breaks of an answer's paragraphs, and nothing else", async () => {
  // ADR 0070. The page shows an answer inside this element.
  const { container } = render(
    <div data-chat-message-role="assistant">
      <AssistantResponse
        content={"第一行：磷脂\n第二行：蛋白质\n\n- 甲\n- 乙\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\nx\ny\n```"}
      />
    </div>,
  );
  await waitFor(() => expect(container.querySelector("table")).not.toBeNull());
  const kept = [...container.querySelectorAll(lineBreakSelector())];
  expect(kept.map((element) => element.textContent)).toEqual(["第一行：磷脂\n第二行：蛋白质"]);
});
