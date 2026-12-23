import { fireEvent, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, expect, it } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { TraceFlow } from "@/features/chat/trace/TracePresentation";
import { initI18n } from "@/i18n/init";

initI18n("zh");
beforeAll(async () => {
  await i18n.changeLanguage("zh");
});

/**
 * The events that `harness_turn.py` publishes for one call that worked. Only
 * the result carries `tool`: `StreamBus.tool_result` adds it.
 */
function call(tool: string, args: object, result: string) {
  const metadata = {
    call_id: `harness-tool-1:${tool}`,
    tool_name: tool,
    call_kind: "tool_planning",
    trace_role: "tool",
    trace_group: "tool_call",
  };
  return [
    ["tool_call", tool, { args, trace_kind: "tool_call", call_state: "running" }],
    ["tool_result", result, { tool, trace_kind: "tool_result", call_state: "complete" }],
    ["progress", "", { trace_kind: "call_status", call_state: "complete" }],
  ].map(([type, content, extra]) => ({
    type,
    content,
    source: "chat",
    stage: "executing",
    timestamp: 1,
    metadata: { ...metadata, ...(extra as object) },
  })) as StreamEvent[];
}

/** The opened row: what each label stands for, with its line breaks. */
function opened(tool: string, args: object, result: string) {
  const { container } = render(<TraceFlow events={call(tool, args, result)} />);
  if (!container.querySelector("dl")) fireEvent.click(screen.getAllByRole("button")[0]);
  return Object.fromEntries(
    [...container.querySelectorAll("dt")].map((label) => [
      label.textContent,
      label.nextElementSibling as HTMLElement,
    ]),
  );
}

it("shows a calculation as it was written, without the reminder for the tutor", () => {
  const steps = ["S = [5, 10]", "S*2*3", "Km = 3 / 0.7"];
  const lines = "S = [5, 10]\nS*2*3 = [30, 60]\nKm = 4.28571428571";
  const reminder = "Check before you answer: µmol and mol must not be mixed.";
  const rows = opened("calculate", { units: "none", steps }, `${lines}\n${reminder}`);
  expect(screen.getByText("计算")).toBeInTheDocument();
  expect(rows.steps.textContent).toBe(steps.join("\n"));
  expect(rows.result.textContent).toBe(lines);
  expect(rows.result.className).toContain("whitespace-pre-wrap");
});

it("keeps the lines of the code that was run", () => {
  const code = "for s in (5, 10):\n    print(1 / s)";
  const rows = opened("exec", { code, language: "python" }, '{"status":"completed"}');
  expect(rows.code.textContent).toBe(code);
  expect(rows.code.className).toContain("whitespace-pre-wrap");
});

it("says which question is read again, not that something was thought", () => {
  const metadata = {
    call_id: "quiz-check-q_3", label: "Checking question 3", call_kind: "llm_reasoning",
    trace_role: "quiz_check", trace_group: "quiz", question_index: 2, trace_kind: "llm_chunk",
  };
  const events = [{ type: "thinking", content: "没有发现错误。", source: "deep_question", stage: "quizzing", timestamp: 1, metadata }];
  const { container } = render(<TraceFlow events={events as unknown as StreamEvent[]} />);
  expect(container.textContent).toContain("核对第 3 题");
  expect(container.textContent).toContain("没有发现错误。");
  expect(container.textContent).not.toContain("思考");
});
