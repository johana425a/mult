import { render, screen } from "@testing-library/react";
import { beforeAll, expect, it } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { TraceFlow } from "@/features/chat/trace/TracePresentation";
import i18n from "i18next";
import { initI18n } from "@/i18n/init";

initI18n("zh");
beforeAll(async () => {
  await i18n.changeLanguage("zh");
});

const step = (
  type: StreamEvent["type"],
  metadata: Record<string, unknown>,
  content = "",
): StreamEvent =>
  ({
    type,
    content,
    source: "mastery",
    stage: "grading",
    timestamp: 1,
    metadata,
  }) as StreamEvent;

// The shape `learning_adapter.py` publishes when the server grades a card.
const graded = {
  call_id: "mastery-grade-1",
  trace_id: "mastery-grade-1",
  phase: "grading",
  label: "Mastery Grade",
  call_kind: "tool_call",
  tool: "mastery_grade",
};

it("names a card the server graded itself", () => {
  render(
    <TraceFlow
      events={[
        step("tool_result", { ...graded, trace_kind: "tool_result" }, "{}"),
        step("progress", {
          ...graded,
          trace_kind: "call_status",
          call_state: "complete",
        }),
      ]}
    />,
  );
  expect(screen.queryByText("Mastery Grade")).toBeNull();
  expect(screen.getByText("批改答案")).toBeInTheDocument();
});

it.each([
  ["Visualization analysis", "分析图示"],
  ["Code retry #2", "第 2 次修正代码"],
])("shows the server's step %s in the reader's language", (label, shown) => {
  render(
    <TraceFlow
      events={[
        step(
          "thinking",
          {
            call_id: "step-1",
            label,
            call_kind: "math_code_generation",
            trace_role: "generate",
            trace_kind: "llm_output",
          },
          "一段说明",
        ),
      ]}
    />,
  );
  expect(screen.getByText(shown)).toBeInTheDocument();
  expect(screen.queryByText(label)).toBeNull();
});
