import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import CalloutBlock from "@/app/(workspace)/learning/books/components/blocks/CalloutBlock";
import CodeBlock from "@/app/(workspace)/learning/books/components/blocks/CodeBlock";
import FlashCardsBlock from "@/app/(workspace)/learning/books/components/blocks/FlashCardsBlock";
import TimelineBlock from "@/app/(workspace)/learning/books/components/blocks/TimelineBlock";
import { initI18n } from "@/i18n/init";
import type { Block } from "@/lib/book-types";

// The renderer itself has its own tests; here it only marks what it was given.
vi.mock("@/components/common/MarkdownRenderer", () => ({
  default: ({ content }: { content: string }) => <div data-testid="formatted">{content}</div>,
}));
initI18n("en");

const block = (payload: Record<string, unknown>) => ({ id: "b1", payload }) as unknown as Block;
const formatted = () => screen.getAllByTestId("formatted").map(node => node.textContent);

it("draws bold text and formulas in every short book block", () => {
  render(<CalloutBlock block={block({ body: "**记住：**没有 $O_2$" })} />);
  render(
    <TimelineBlock
      block={block({ events: [{ date: "1961", title: "$H^+$", description: "**化学渗透**" }] })}
    />,
  );
  render(<CodeBlock block={block({ code: "1", explanation: "每个 $NADH$ 折 2.5" })} />);
  render(
    <FlashCardsBlock
      block={block({ cards: [{ front: "$NAD^+$ 是什么？", back: "**辅酶**", hint: "$e^-$" }] })}
    />,
  );
  expect(formatted()).toEqual(
    expect.arrayContaining([
      "**记住：**没有 $O_2$",
      "$H^+$",
      "**化学渗透**",
      "每个 $NADH$ 折 2.5",
      "$NAD^+$ 是什么？",
      "Hint: $e^-$",
    ]),
  );
  fireEvent.click(screen.getByRole("button", { name: "Flip" }));
  expect(formatted()).toContain("**辅酶**");
});
