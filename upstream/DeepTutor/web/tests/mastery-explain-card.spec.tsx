import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/components/common/InlineMarkdown", () => ({
  default: ({ content }: { content: string }) => <span data-drawn="true">{content}</span>,
}));

import MasteryExplainCard from "../components/chat/home/MasteryExplainCard";
import { lastMessageWithLearningCard } from "../lib/mastery-explain";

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

  it("says a point went back to learning only when it had been mastered", () => {
    const card = (backInLearning?: boolean) => (
      <MasteryExplainCard
        prompt="p"
        focus={[]}
        readOnly
        feedback={{ verdict: "wrong", summary: "s", backInLearning }}
        onSubmit={() => undefined}
      />
    );
    const { rerender } = render(card());
    expect(screen.getByText("Get this point right first, then move on.")).toBeTruthy();
    expect(screen.queryByText(/back in learning/)).toBeNull();
    rerender(card(true));
    expect(screen.getByText(/back in learning/)).toBeTruthy();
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

  it("shows the whole lesson written after a wrong answer", () => {
    render(
      <MasteryExplainCard
        prompt="Pyruvate enters the matrix before it is oxidised."
        focus={[]}
        readOnly
        feedback={{ verdict: "partial", summary: "Start from the pyruvate." }}
        onSubmit={() => undefined}
      />,
    );
    expect(screen.getByText("Start from the pyruvate.")).toBeTruthy();
    expect(screen.getByText("Pyruvate enters the matrix before it is oxidised.")).toBeTruthy();
  });

  it("shows the comment on a right explanation once", () => {
    render(
      <MasteryExplainCard
        prompt={"## 点评\nBoth ways count, and the net is zero."}
        focus={[]}
        readOnly
        feedback={{ verdict: "partial", summary: "Both ways count, and the net is zero.", nextActions: ["variant", "continue"] }}
        onSubmit={() => undefined}
      />,
    );
    expect(screen.getAllByText("Both ways count, and the net is zero.")).toHaveLength(1);
    expect(screen.queryByText("点评")).toBeNull();
  });

  it("sends the learner's own words and nothing else", async () => {
    const onSubmit = vi.fn();
    const { unmount } = render(
      <MasteryExplainCard prompt="Say it" focus={[]} kind="chapter_test" onSubmit={onSubmit} />,
    );
    fireEvent.change(screen.getByRole("textbox"), { target: { value: " 不知道 " } });
    fireEvent.click(screen.getByText("Submit"));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith("不知道"));
    unmount();

    render(
      <MasteryExplainCard prompt="Pick one" focus={[]} options={["alpha", "beta"]} onSubmit={onSubmit} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^B\./ }));
    fireEvent.click(screen.getByText("Submit"));
    await waitFor(() => expect(onSubmit).toHaveBeenLastCalledWith("B. beta"));
  });

  it("can be handed in from the keyboard", async () => {
    const onSubmit = vi.fn();
    const { unmount } = render(<MasteryExplainCard prompt="Say it" focus={[]} onSubmit={onSubmit} />);
    const field = screen.getByRole("textbox");
    fireEvent.change(field, { target: { value: "It stores energy." } });
    fireEvent.keyDown(field, { key: "Enter" });
    fireEvent.keyDown(field, { key: "Enter", ctrlKey: true, isComposing: true });
    expect(onSubmit).not.toHaveBeenCalled();
    fireEvent.keyDown(field, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(onSubmit).toHaveBeenCalledExactlyOnceWith("It stores energy."));
    unmount();

    render(<MasteryExplainCard prompt="Pick one" focus={[]} options={["alpha", "beta"]} onSubmit={onSubmit} />);
    const option = screen.getByRole("button", { name: /^B\./ });
    fireEvent.click(option);
    fireEvent.keyDown(option, { key: "Enter" });
    await waitFor(() => expect(onSubmit).toHaveBeenLastCalledWith("B. beta"));
  });

  it("draws its choices, which may be formulas", () => {
    render(
      <MasteryExplainCard
        prompt="Pick one"
        focus={[]}
        options={["A. $K_m=[S]$", "B、$V_{\\max}$ 不变", "plain"]}
        onSubmit={vi.fn()}
      />,
    );
    const choices = screen.getAllByRole("button", { name: /^[A-D]\./ });
    expect(choices.map((choice) => choice.querySelector("[data-drawn]")?.textContent)).toEqual([
      "$K_m=[S]$",
      "$V_{\\max}$ 不变",
      "plain",
    ]);
  });

  describe("micro drill", () => {
    const drill = (points: unknown[], result: Record<string, unknown> = {}) => {
      window.history.pushState(
        {},
        "",
        "/learning/mastery/topic_test/sessions/unified_test?dt_workspace=ws_test",
      );
      const fetchMock = vi.fn(async (input: unknown) => ({
        ok: true,
        json: async () =>
          String(input).includes("micro-drill/result")
            ? { success: true, content: "Correct. Remaining: 5", ...result }
            : { covered: 0, total: 6, complete: false, points },
      }));
      vi.stubGlobal("fetch", fetchMock);
      const onSubmit = vi.fn();
      const card = (disabled = false) => (
        <MasteryExplainCard
          prompt="Pick one"
          focus={[]}
          progress="1/6"
          pointId="point_1"
          options={["A. alpha", "B. beta", "C. gamma", "D. delta"]}
          disabled={disabled}
          onSubmit={onSubmit}
        />
      );
      const { rerender } = render(card());
      return { fetchMock, onSubmit, stream: (on: boolean) => rerender(card(on)) };
    };
    const open = { point_id: "point_1", covered: false, correct: false, answer: "", correct_answer: "" };

    afterEach(() => vi.unstubAllGlobals());

    it("says once what to do, and nothing more after a choice", () => {
      drill([open]);
      expect(screen.getAllByText(/Choose/)).toHaveLength(1);
      fireEvent.click(screen.getByRole("button", { name: /^A\./ }));
      expect(screen.queryByText(/Choose/)).toBeNull();
      expect(screen.getByText(/^Selected/)).toBeTruthy();
    });

    it("sends point_id, shows the result and waits for the learner to go on", async () => {
      const { fetchMock, onSubmit } = drill([open], {
        correct: false,
        correct_answer: "B",
        covered: 1,
        total: 6,
      });
      fireEvent.click(screen.getByRole("button", { name: /^A\./ }));
      fireEvent.click(screen.getByText("Submit"));
      const next = await screen.findByText("Next error point");
      const call = fetchMock.mock.calls.find((entry) =>
        String(entry[0]).includes("micro-drill/result"),
      ) as unknown as [unknown, RequestInit];
      expect(JSON.parse(String(call[1].body))).toEqual({ point_id: "point_1", answer: "A" });
      expect(screen.getByText(/^Not quite/)).toBeTruthy();
      expect(screen.queryByText(/Remaining/)).toBeNull();
      expect(onSubmit).not.toHaveBeenCalled();
      fireEvent.click(next);
      await waitFor(() =>
        expect(onSubmit).toHaveBeenCalledWith("Give me a micro-drill on the next error point."),
      );
    });

    it("keeps an answer that the server refused", async () => {
      drill([open], { success: false });
      fireEvent.click(screen.getByRole("button", { name: /^A\./ }));
      fireEvent.click(screen.getByText("Submit"));
      expect(await screen.findByText("Not sent")).toBeTruthy();
      expect(screen.getByText("Submit")).toBeTruthy();
    });

    it("shows what was answered when the page is opened again", async () => {
      drill([{ ...open, covered: true, correct: true, answer: "C", correct_answer: "C" }]);
      expect(await screen.findByText("Correct")).toBeTruthy();
      expect(screen.queryByText("Submit")).toBeNull();
    });

    it("shows an answer that was typed in the composer", async () => {
      const points = [{ ...open }];
      const { stream } = drill(points);
      stream(true);
      Object.assign(points[0], { covered: true, correct: false, answer: "A", correct_answer: "C" });
      stream(false);
      expect(await screen.findByText(/^Not quite/)).toBeTruthy();
      expect(screen.queryByText("Submit")).toBeNull();
    });
  });
});

describe("MasteryExplainCard once the course went on", () => {
  it("takes no answer and offers no next step any more", () => {
    const { rerender } = render(
      <MasteryExplainCard prompt="什么是机会成本？" focus={[]} replaced onSubmit={() => undefined} />,
    );
    expect(screen.getByText("什么是机会成本？")).toBeTruthy();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();

    rerender(
      <MasteryExplainCard
        prompt=""
        focus={[]}
        readOnly
        replaced
        feedback={{ verdict: "wrong", summary: "你错在碳源", nextActions: ["continue"] }}
        onSubmit={() => undefined}
      />,
    );
    expect(screen.getByText("你错在碳源")).toBeTruthy();
    expect(screen.queryByText("I understand, continue")).toBeNull();
  });
});

describe("lastMessageWithLearningCard", () => {
  const card = (key: string, body: object) => ({
    role: "assistant",
    events: [{ type: "tool_result", metadata: { tool_metadata: { [key]: body } } } as never],
  });
  const plain = { role: "assistant", events: [] };
  const learner = { role: "user" };

  it("finds the newest card and looks past plain replies", () => {
    const explain = card("mastery_explain", { prompt: "什么是机会成本？" });
    const question = card("mastery_question", {
      question_id: "q1", prompt: "哪一项是机会成本？",
      options: [{ label: "A", body: "放弃的收入" }, { label: "B", body: "学费" }],
    });
    expect(lastMessageWithLearningCard([])).toBe(-1);
    expect(lastMessageWithLearningCard([learner, plain])).toBe(-1);
    // A side question does not close the card above it.
    expect(lastMessageWithLearningCard([explain, learner, plain])).toBe(0);
    expect(lastMessageWithLearningCard([explain, learner, question, learner, plain])).toBe(2);
  });
});
