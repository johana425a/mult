import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import i18n from "i18next";
import { beforeAll, expect, it, vi } from "vitest";

import type { StreamEvent } from "@/features/chat/model/protocol";
import { TraceFlow } from "@/features/chat/trace/TracePresentation";
import { NOT_APPROVED } from "@/features/chat/trace/approval";
import { initI18n } from "@/i18n/init";
import { isInReadersLanguage } from "@/lib/readers-language";

vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}));

initI18n("zh");
beforeAll(async () => {
  await i18n.changeLanguage("zh");
});

const ENGLISH = "The user asks 糖酵解在哪里进行. I should answer briefly that glycolysis runs in the cytosol.";
const CHINESE = "学习者问的是糖酵解的场所，先说明在细胞质基质，再提 ATP 和 NADH 的去向。";

const event = (type: string, content: string, metadata: object) =>
  ({ type, content, source: "chat", stage: "responding", timestamp: 1, metadata }) as StreamEvent;

/** One round of the model's notes; without an end it is still being written. */
function notes(text: string, ended = true) {
  const round = { call_id: "round-1", call_kind: "agent_loop_round" };
  return [
    event("progress", "", { ...round, trace_kind: "call_status", call_state: "running" }),
    event("thinking", text, round),
    ...(ended
      ? [event("progress", "", { ...round, trace_kind: "call_status", call_state: "complete" })]
      : []),
  ];
}

it("previews the model's notes when they are in the reader's language", () => {
  const { container } = render(<TraceFlow events={notes(CHINESE)} />);
  expect(container.textContent).toContain("学习者问的是糖酵解的场所");
});

it("keeps notes in English folded, and opens them on request", () => {
  const { container } = render(<TraceFlow events={notes(ENGLISH)} />);
  expect(container.textContent).not.toContain("The user asks");
  fireEvent.click(screen.getAllByRole("button")[0]);
  expect(container.textContent).toContain("I should answer briefly");
});

it("does not open notes in English while they are being written", () => {
  const { container, rerender } = render(<TraceFlow events={notes(ENGLISH, false)} isStreaming />);
  expect(container.querySelector('[aria-expanded="true"]')).toBeNull();
  rerender(<TraceFlow events={notes(CHINESE, false)} isStreaming />);
  expect(container.querySelector('[aria-expanded="true"]')).not.toBeNull();
});

it("leaves the English interface as it was", async () => {
  await i18n.changeLanguage("en");
  const { container } = render(<TraceFlow events={notes(ENGLISH)} />);
  expect(container.textContent).toContain("The user asks");
  cleanup();
  await i18n.changeLanguage("zh");
});

it.each([
  [CHINESE, true],
  [ENGLISH, false],
  ['The user asks "请解释一下糖酵解过程以及它在细胞中的位置和调控方式', false],
  ["先算“Km apparent”，再看 Lineweaver-Burk plot 的斜率。", true],
  ["ATP 合成酶利用 H+ 梯度", true],
  ["S = [5, 10]", true],
  ["Need to check Km.", false],
])("tells whether %j is in Chinese", (text, readable) => {
  expect(isInReadersLanguage(text, "zh")).toBe(readable);
});

function command(result: string) {
  const call = {
    call_id: "harness-tool-1",
    tool_name: "pwsh",
    call_kind: "tool_planning",
    trace_role: "tool",
    trace_group: "tool_call",
  };
  return [
    event("tool_call", "pwsh", {
      ...call, args: { command: "Get-Date" }, trace_kind: "tool_call", call_state: "running",
    }),
    event("tool_result", result, {
      ...call, tool: "pwsh", trace_kind: "tool_result", call_state: "error",
    }),
    event("progress", "", { ...call, trace_kind: "call_status", call_state: "error" }),
  ];
}

it("says that a command the learner did not approve was not run", () => {
  const { container } = render(
    <TraceFlow
      events={command(
        "Error: Terminal command was not approved. Do not retry it or work around the decision.",
      )}
    />,
  );
  expect(container.textContent).toContain("没有得到同意，未执行");
  expect(container.textContent).not.toContain("没有成功");
  if (!container.querySelector("dl")) fireEvent.click(screen.getAllByRole("button")[0]);
  // What was refused stays readable; the sentence for the model does not show.
  expect(container.textContent).toContain("Get-Date");
  expect(container.textContent).not.toContain("Do not retry it");
});

it("still says that a command failed when it ran and failed", () => {
  const { container } = render(<TraceFlow events={command("Error: exit code 1")} />);
  expect(container.textContent).toContain("没有成功");
});

it("knows the sentences that the Host really sends", () => {
  const host = readFileSync(
    resolve(__dirname, "../../../../integration/harness/workspaces.mjs"),
    "utf8",
  );
  for (const sentence of NOT_APPROVED) expect(host).toContain(`'${sentence} Do not retry it`);
});
