import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import SubagentRunTranscript from "@/components/chat/home/SubagentRunTranscript";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { initI18n } from "@/i18n/init";

initI18n("zh");

const line = (channel: string, content: string, merge?: string): StreamEvent => ({
  type: "progress", source: "", stage: "", content, timestamp: 0,
  metadata: { trace_kind: "subagent_event", subagent_channel: channel, ...(merge ? { subagent_merge_id: merge } : {}) },
});

it("shows a growing answer once and says in Chinese that a new session began", () => {
  render(<SubagentRunTranscript events={[
    line("log", "The earlier session no longer exists. Starting a new one."),
    line("log", "npm warn something"),
    line("text", "细胞", "1:a"),
    line("text", "细胞膜由磷脂双分子层构成。", "1:a"),
  ]} />);
  expect(screen.getByText("之前的会话已经不在了，正在开始新会话。")).toBeInTheDocument();
  expect(screen.getByText("npm warn something")).toBeInTheDocument();
  expect(screen.getByText("细胞膜由磷脂双分子层构成。")).toBeInTheDocument();
  expect(screen.queryByText("细胞")).toBeNull();
});
