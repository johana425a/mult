import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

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
import { readExplainCard } from "../lib/mastery-explain";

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

  it("shows the lesson of a correction card", () => {
    const card = readExplainCard({
      type: "tool_result",
      metadata: {
        tool_metadata: {
          mastery_explain: {
            prompt: "高温时胆固醇限制运动。",
            teaching_text: "高温时胆固醇限制运动。",
            kind: "reteach",
            feedback: { verdict: "wrong", summary: "先看这份讲解。", nextActions: ["continue"] },
          },
        },
      },
    } as never);
    expect(card).not.toBeNull();
    render(<MasteryExplainCard {...card!} readOnly onSubmit={() => undefined} />);
    expect(screen.getByText("先看这份讲解。")).toBeTruthy();
    expect(screen.getAllByText("高温时胆固醇限制运动。")).toHaveLength(1);
  });

  it("puts the lesson above the question it prepares", () => {
    render(
      <MasteryExplainCard prompt="什么是机会成本？" teachingText="放弃的最佳选择就是成本。" focus={[]} onSubmit={() => undefined} />,
    );
    const lesson = screen.getByText("放弃的最佳选择就是成本。");
    const ask = screen.getByText("什么是机会成本？");
    expect(lesson.compareDocumentPosition(ask) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("textbox")).toBeTruthy();
  });

  it("labels restate and chapter-test cards", () => {
    const { rerender } = render(
      <MasteryExplainCard prompt="Say it" focus={[]} kind="restate" onSubmit={() => undefined} />,
    );
    expect(screen.getByText("Restate")).toBeTruthy();
    rerender(
      <MasteryExplainCard prompt="Say it" focus={[]} kind="chapter_test" onSubmit={() => undefined} />,
    );
    expect(screen.getByText("Chapter test")).toBeTruthy();
    rerender(
      <MasteryExplainCard prompt="Say it" focus={[]} kind="practice" onSubmit={() => undefined} />,
    );
    expect(screen.queryByText("Chapter test")).toBeNull();
    expect(screen.queryByText("Restate")).toBeNull();
  });

  it("sends point_id with a micro drill choice", async () => {
    window.history.pushState(
      {},
      "",
      "/learning/mastery/topic_test/sessions/unified_test?dt_workspace=ws_test",
    );
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ content: "Correct. Remaining: 5" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    render(
      <MasteryExplainCard
        prompt="Pick one"
        focus={[]}
        progress="1/6"
        pointId="point_1"
        options={["A. alpha", "B. beta", "C. gamma", "D. delta"]}
        onSubmit={() => undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "A" }));
    fireEvent.click(screen.getByText("Submit"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const call = fetchMock.mock.calls.find((entry) =>
      String(entry[0]).includes("micro-drill/result"),
    );
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body).toEqual({ point_id: "point_1", answer: "A" });
    vi.unstubAllGlobals();
  });
});
