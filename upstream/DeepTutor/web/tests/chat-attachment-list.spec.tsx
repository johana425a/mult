import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { ChatMessageList } from "@/features/chat/messages";
import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import { initI18n } from "@/i18n/init";

initI18n("zh");

function show(attachments: object[]) {
  render(
    <ChatMessageList
      messages={[{ id: 1, role: "user", content: "这一页讲了什么？", attachments }] as unknown as MessageItem[]}
      isStreaming={false}
      sessionId="session"
      onCopyAssistantMessage={async () => undefined}
      onRegenerateMessage={async () => undefined}
    />,
  );
}

const page = { type: "image", id: "rv-1", filename: "original-page-1.png", url: "/files/a", embedded: true };

it("does not list a picture of the open page as something the learner attached", () => {
  show([page]);
  expect(screen.getByText("这一页讲了什么？")).toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("附件");
  expect(document.body).not.toHaveTextContent("original-page-1.png");
});

it("still lists the learner's own file", () => {
  show([page, { type: "file", id: "f", filename: "讲义.pdf", url: "/files/b" }]);
  expect(document.body).toHaveTextContent("讲义.pdf");
  expect(document.body).not.toHaveTextContent("original-page-1.png");
});
