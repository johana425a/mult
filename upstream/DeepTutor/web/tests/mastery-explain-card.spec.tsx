import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/components/common/InlineMarkdown", () => ({
  default: ({ content }: { content: string }) => <span>{content}</span>,
}));

import MasteryExplainCard from "../components/chat/home/MasteryExplainCard";

describe("MasteryExplainCard structured feedback", () => {
  it("renders the reference answer and rubric", () => {
    render(
      <MasteryExplainCard
        prompt="fallback"
        focus={[]}
        progress="2/5"
        readOnly
        feedback={{
          verdict: "wrong",
          summary: "你错在碳源",
          correctAnswer: "EMB 用乳糖",
          reasoningSteps: ["选培养基"],
          rubric: [{ point: "碳源", status: "wrong", correction: "不是葡萄糖" }],
          variantQuestion: "为什么 EMB 用乳糖？",
        }}
        onSubmit={() => undefined}
      />,
    );
    expect(
      screen.getByText((_, node) => node?.textContent === "Micro drill progress 2/5"),
    ).toBeTruthy();
    expect(screen.queryByText("fallback")).toBeNull();
    expect(screen.getByText("EMB 用乳糖")).toBeTruthy();
    expect(screen.getByText("碳源")).toBeTruthy();
    expect(screen.getByText("Generate variant question")).toBeTruthy();
    fireEvent.click(screen.getByText("Show variant question"));
    expect(screen.getByText("为什么 EMB 用乳糖？")).toBeTruthy();
  });
});
