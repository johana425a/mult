import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import ResearchOutlineEditor from "@/components/research/ResearchOutlineEditor";
import { initI18n } from "@/i18n/init";

initI18n("zh");
beforeEach(() => sessionStorage.clear());

const proposed = [{ title: "竞争性抑制", overview: "Km" }, { title: "别构调节", overview: "" }];
type Card = Parameters<typeof ResearchOutlineEditor>[0];
const card = (props: Partial<Card> = {}) => (
  <ResearchOutlineEditor id="t1" outline={proposed} onConfirm={async () => true} {...props} />
);
const titles = () => screen.getAllByPlaceholderText("子主题标题…").map((input) => (input as HTMLInputElement).value);
const change = (at: number, value: string) =>
  fireEvent.change(screen.getAllByPlaceholderText("子主题标题…")[at], { target: { value } });

it("keeps what the learner changes when the page is opened again", () => {
  render(card());
  change(0, "非竞争性抑制");
  fireEvent.click(screen.getByRole("button", { name: "添加子主题" }));
  change(2, "我加的一节");
  fireEvent.click(screen.getAllByRole("button", { name: "移除" })[1]);
  cleanup();
  render(card());
  expect(titles()).toEqual(["非竞争性抑制", "我加的一节"]);
  cleanup();
  render(card({ id: "t2" }));
  expect(titles()).toEqual(["竞争性抑制", "别构调节"]);
});

it("shows the outline the report is written from, not the one the model proposed", () => {
  const confirmed = [{ title: "我改的标题", overview: "" }];
  const { rerender } = render(card({ confirmed, status: "researching" }));
  expect(screen.getByText("研究中")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /研究大纲/ }));
  expect(screen.getByText("我改的标题")).toBeInTheDocument();
  expect(screen.queryByText("竞争性抑制")).toBeNull();
  // After a failure the next attempt starts from there.
  rerender(card({ confirmed, status: "failed" }));
  expect(titles()).toEqual(["我改的标题"]);
  expect(screen.getByRole("button", { name: "重试研究" })).toBeEnabled();
});

it("starts with the changed outline and can be changed again when nothing was started", async () => {
  let answer = (_started: boolean) => {};
  const onConfirm = vi.fn(() => new Promise<boolean>((resolve) => { answer = resolve; }));
  render(card({ onConfirm }));
  change(1, "  ");
  change(0, "非竞争性抑制");
  fireEvent.click(screen.getByRole("button", { name: "开始研究" }));
  expect(onConfirm).toHaveBeenCalledWith([{ title: "非竞争性抑制", overview: "Km" }]);
  expect(screen.getByText("研究中")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "开始研究" })).toBeNull();
  await act(async () => answer(false));
  expect(screen.getByRole("button", { name: "开始研究" })).toBeEnabled();
  expect(titles()[0]).toBe("非竞争性抑制");
});
