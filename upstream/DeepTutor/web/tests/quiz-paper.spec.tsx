import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import QuizConfigPanel from "@/components/quiz/QuizConfigPanel";
import { initI18n } from "@/i18n/init";
import { buildQuizWSConfig, DEFAULT_QUIZ_CONFIG } from "@/lib/quiz-types";

initI18n("zh");

const mimic = { ...DEFAULT_QUIZ_CONFIG, mode: "mimic" } as const;
const word = new File(["PK"], "期中试卷.docx");
const photo = new File(["x"], "试卷第 2 页.jpg", { type: "image/jpeg" });

function show(papers: string[]) {
  const added = vi.fn();
  const removed = vi.fn();
  const onPage = vi.fn();
  const { container } = render(
    // Like the page, which leaves files alone that were taken further inside.
    <div onDrop={(event) => { if (!event.defaultPrevented) onPage(); }}>
      <QuizConfigPanel
        value={mimic} onChange={vi.fn()} papers={papers} onAddPapers={added} onRemovePaper={removed}
      />
    </div>,
  );
  return { added, removed, onPage, picker: container.querySelector<HTMLInputElement>("input[type=file]")! };
}

it("takes a paper in any form that a message can carry", () => {
  const { added, onPage, picker } = show([]);
  expect(screen.getByText(/每道新题仿照试卷里的一道/)).toBeInTheDocument();
  expect(screen.queryByText("解析目录")).toBeNull();
  for (const kind of [".pdf", ".docx", "image/*"]) expect(picker.accept).toContain(kind);
  fireEvent.change(picker, { target: { files: [word, photo] } });
  expect(added).toHaveBeenLastCalledWith([word, photo]);
  fireEvent.drop(screen.getByText("添加试卷"), { dataTransfer: { files: [word] } });
  expect(added).toHaveBeenLastCalledWith([word]);
  expect(onPage).not.toHaveBeenCalled(); // The page would attach it a second time.
});

it("lists the files that go with the message", () => {
  const { removed } = show(["期中试卷.docx", "试卷第 2 页.jpg"]);
  expect(screen.getByText("再加一个文件")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "移除 试卷第 2 页.jpg" }));
  expect(removed).toHaveBeenCalledWith(1);
});

it("makes as many questions as the message says", () => {
  expect(buildQuizWSConfig(mimic, "仿照它出 4 道题")).toMatchObject({ mode: "mimic", max_questions: 4 });
  expect(buildQuizWSConfig(mimic, "仿照它出一套新题")).toMatchObject({ max_questions: 50 });
});
