import { render, screen } from "@testing-library/react";
import { beforeAll, expect, it } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { TraceFlow, toolActionLabel } from "@/features/chat/trace/TracePresentation";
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

it("says which pages of a material are being opened", () => {
  render(
    <TraceFlow
      events={[
        step("tool_call", {
          call_id: "read-1",
          call_kind: "tool_call",
          tool_name: "read_source",
          args: { source_id: "wf-1", pages: "12-14, 30", source_name: "生物化学.pdf" },
        }, "read_source"),
      ]}
    />,
  );
  expect(screen.getByText("生物化学.pdf · 第 12–14、30 页")).toBeInTheDocument();
});

it("names every built-in tool in the learner's language, in the activity list too", () => {
  const t = i18n.getFixedT("zh");
  const builtIn = "apply_setting ask_user brainstorm consult_subagent course_edit course_handoff course_material course_overview cron exec execute_workspace_task geogebra_analysis github ima_add_url ima_list ima_note_search ima_read ima_write_note imagegen inspect_setup invoke_other kb_files knowledge_frontier learning_status learning_update list_notebook load_tools load_workspace_dependencies marginnote_cards marginnote_documents marginnote_links marginnote_list marginnote_read marginnote_search marginnote_tags mastery_assess mastery_build mastery_defer_objective mastery_explain mastery_grade mastery_leave mastery_materials mastery_micro_drill mastery_micro_drill_result mastery_mode mastery_new_session mastery_note_explained mastery_open_session mastery_paths mastery_practice mastery_profile mastery_quiz mastery_repair_question mastery_reteach mastery_revise mastery_sessions mastery_skip_question mastery_status mastery_switch mastery_topics material_outline obsidian_append obsidian_backlinks obsidian_create_note obsidian_links obsidian_list obsidian_read obsidian_search obsidian_set_property obsidian_tags paper_search partner_memorize partner_read partner_search preprint propose_partner question_bank rag read_material read_memory read_skill read_source reader_annotate reader_goto reading_list_tabs reading_switch_tab reason request_credential research_audit research_lit run_setup_job search_material solve_finish_step solve_plan solve_replan submit_visualization videogen view_figure web_fetch web_search workspace_document_image workspace_document_prepare workspace_document_read workspace_export workspace_list workspace_present workspace_read workspace_search write_memory write_note zotero_search".split(" ");
  const english = builtIn.filter((name) => !/[\u4e00-\u9fff]/.test(toolActionLabel(name, t)));
  expect(english).toEqual([]);
  expect(toolActionLabel("mcp_wolfram_alpha", t)).toBe("mcp_wolfram_alpha");
});
