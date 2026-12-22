import { render, screen } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, expect, it } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { TraceFlow } from "@/features/chat/trace/TracePresentation";
import { initI18n } from "@/i18n/init";

initI18n("zh");
beforeAll(async () => {
  await i18n.changeLanguage("zh");
});

/** The three events that `harness_turn.py` publishes for one call. */
function call(tool: string, args: object, state: "complete" | "error") {
  const metadata = {
    call_id: `harness-tool-1:${tool}`,
    tool_name: tool,
    call_kind: "tool_planning",
    trace_role: "tool",
    trace_group: "tool_call",
  };
  return [
    ["tool_call", tool, { args, trace_kind: "tool_call", call_state: "running" }],
    ["tool_result", "…", { tool, trace_kind: "tool_result", call_state: state }],
    ["progress", "", { trace_kind: "call_status", call_state: state }],
  ].map(([type, content, extra]) => ({
    type,
    content,
    source: "chat",
    stage: "executing",
    timestamp: 1,
    metadata: { ...metadata, ...(extra as object) },
  })) as StreamEvent[];
}

it("says that a search failed, and what was searched for", () => {
  render(
    <TraceFlow
      events={call("web_search", { queries: ["生物化学 第四版", "出版年份"] }, "error")}
    />,
  );
  expect(screen.getByText("联网搜索 · 没有成功")).toBeInTheDocument();
  expect(screen.getByText("生物化学 第四版 · 出版年份")).toBeInTheDocument();
});

it("leaves a search that worked as it is", () => {
  render(<TraceFlow events={call("web_search", { query: "ATP" }, "complete")} />);
  expect(screen.getByText("联网搜索")).toBeInTheDocument();
});

it("keeps quiet about a tutor step that the server put off", () => {
  render(<TraceFlow events={call("mastery_quiz", {}, "error")} />);
  expect(screen.queryByText(/没有成功/)).toBeNull();
});
