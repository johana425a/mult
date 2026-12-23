import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const calls = vi.hoisted(() => ({ markdown: 0, colouring: 0 }));

vi.mock("react-markdown", async (load) => {
  const real = await load<typeof import("react-markdown")>();
  return {
    ...real,
    default: (props: Parameters<typeof real.default>[0]) => {
      calls.markdown += 1;
      return real.default(props);
    },
  };
});
vi.mock("react-syntax-highlighter", () => ({
  Prism: ({ children }: { children: string }) => {
    calls.colouring += 1;
    return <pre>{children}</pre>;
  },
}));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({
    codeBlockTheme: "one-dark",
    codeBlockShowLineNumbers: false,
    codeBlockWrapLongLines: false,
  }),
}));

import { InlineFileCardProvider } from "@/components/common/InlineFileCard";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import SimpleMarkdownRenderer from "@/components/common/SimpleMarkdownRenderer";
import type { StreamEvent } from "@/features/chat/model/protocol";

const CODE = "```python\ndef f(x):\n    return x\n```\n\n";
const delta = (seq: number) =>
  ({ type: "content", content: "字", metadata: {}, seq }) as unknown as StreamEvent;
const file = (filename: string) =>
  ({
    type: "tool_result",
    content: "",
    metadata: {
      tool_metadata: { artifacts: [{ filename, url: `/files/${filename}` }] },
    },
  }) as unknown as StreamEvent;

beforeEach(() => {
  calls.markdown = 0;
  calls.colouring = 0;
});
afterEach(cleanup);

it.each([
  ["rich", RichMarkdownRenderer],
  ["simple", SimpleMarkdownRenderer],
])(
  "the %s renderer reads a text once, however many events arrive around it",
  (_name, Renderer) => {
    // Every piece of an answer makes a new list of events and a new, empty
    // list of attachments.
    const page = (events: StreamEvent[]) => (
      <InlineFileCardProvider attachments={[]} events={events}>
        <Renderer content="报告在 a.pdf 里" />
      </InlineFileCardProvider>
    );
    const events = [file("a.pdf")];
    const view = render(page(events));
    const first = calls.markdown;
    for (let n = 0; n < 5; n += 1) {
      events.push(delta(n));
      view.rerender(page([...events]));
    }
    expect(calls.markdown).toBe(first);
    expect(view.container.querySelector("button")?.textContent).toBe("a.pdf");
  },
);

it("a file that arrives later still becomes a link in the text", () => {
  const page = (events: StreamEvent[]) => (
    <InlineFileCardProvider attachments={[]} events={events}>
      <SimpleMarkdownRenderer content="报告在 a.pdf 里" />
    </InlineFileCardProvider>
  );
  const view = render(page([delta(1)]));
  expect(view.container.querySelector("button")).toBeNull();
  view.rerender(page([delta(1), file("a.pdf")]));
  expect(view.container.querySelector("button")?.textContent).toBe("a.pdf");
});

it("a finished code block is not coloured again while the text below it grows", async () => {
  const view = render(<RichMarkdownRenderer content={`${CODE}一`} enableCode />);
  await waitFor(() => expect(calls.colouring).toBeGreaterThan(0));
  const first = calls.colouring;
  for (const text of ["一二", "一二三", "一二三四"]) {
    view.rerender(<RichMarkdownRenderer content={CODE + text} enableCode />);
  }
  expect(view.container.textContent).toContain("一二三四");
  expect(calls.colouring).toBe(first);
});
