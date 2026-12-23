import { useRef, useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { MessageSquare } from "lucide-react";
import { expect, it, vi } from "vitest";

import ChatComposer from "@/components/chat/home/ChatComposer";
import type { KnowledgeBase } from "@/lib/knowledge-helpers";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const chat = { value: "", label: "Chat", description: "", icon: MessageSquare, allowedTools: [] };
const nothing = () => {};
// The account's library as the page gets it, while a goal saved `account:kb:生化`.
const library = ["生化", "细胞", "英语"].map((name) => ({ id: `admin:kb:${name}`, name }));

function Harness({ bases = library, saved }: { bases?: KnowledgeBase[]; saved: string[] }) {
  const [selected, setSelected] = useState(saved);
  const [open, setOpen] = useState(false);
  const composerRef = useRef<HTMLDivElement>(null);
  const capMenuRef = useRef<HTMLDivElement>(null);
  const capBtnRef = useRef<HTMLButtonElement>(null);
  const spaceMenuRef = useRef<HTMLDivElement>(null);
  const spaceBtnRef = useRef<HTMLButtonElement>(null);
  const dragCounter = useRef(0);
  return (
    <>
      <output>{selected.join(" ")}</output>
      <ChatComposer
        {...{ composerRef, capMenuRef, capBtnRef, spaceMenuRef, spaceBtnRef, dragCounter }}
        dragging={false}
        capMenuOpen={false}
        spaceMenuOpen={open}
        hasMessages={false}
        attachments={[]}
        attachmentError={null}
        activeCap={chat}
        capabilities={[chat]}
        knowledgeBases={bases}
        selectedKnowledgeBases={selected}
        onKnowledgeBasesChange={setSelected}
        llmOptions={[]}
        activeLLMDefault={null}
        llmSelection={null}
        llmOptionsLoading={false}
        llmOptionsError={false}
        selectedNotebookRecords={[]}
        selectedBookReferences={[]}
        selectedHistorySessions={[]}
        selectedAgentSessions={[]}
        selectedQuestionEntries={[]}
        notebookReferenceGroups={[]}
        selectedPersona={null}
        selectedMemoryFiles={[]}
        isStreaming={false}
        isVisualizeMode={false}
        onSetCapMenuOpen={nothing}
        onSetSpaceMenuOpen={setOpen}
        onSelectLLM={nothing}
        onSelectNotebookPicker={nothing}
        onSelectBookPicker={nothing}
        onSelectHistoryPicker={nothing}
        onSelectAgentsPicker={nothing}
        onSelectQuestionBankPicker={nothing}
        onSelectPersonaPicker={nothing}
        onSelectMemoryPicker={nothing}
        onClearPersona={nothing}
        onToggleMemoryFile={nothing}
        onSend={nothing}
        onRemoveAttachment={nothing}
        onRemoveHistory={nothing}
        onRemoveAgent={nothing}
        onRemoveBookReference={nothing}
        onRemoveNotebook={nothing}
        onRemoveQuestion={nothing}
        onDragEnter={nothing}
        onDragLeave={nothing}
        onDragOver={nothing}
        onDrop={nothing}
        onPaste={nothing}
        onAddFiles={nothing}
        onSelectCapability={nothing}
        onCancelStreaming={nothing}
      />
    </>
  );
}

async function openLibrary() {
  fireEvent.click(await screen.findByRole("button", { name: /^Resources/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Knowledge\s*\d/ }));
}

const row = (name: string) =>
  screen.getAllByRole("button").find(
    (button) => button.hasAttribute("aria-pressed") && button.textContent === name,
  )!;

it("ticks the base that a goal uses and takes it away with one click", async () => {
  render(<Harness saved={["account:kb:生化"]} />);
  await openLibrary();
  expect(row("生化")).toHaveAttribute("aria-pressed", "true");
  expect(row("细胞")).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(row("生化"));
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
});

it("takes all of them away at once", async () => {
  render(<Harness saved={["account:kb:生化", "细胞", "英语"]} />);
  await openLibrary();
  fireEvent.click(screen.getByRole("button", { name: "Reset" }));
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
});

it("keeps one base of the engine that answers from one index at a time", async () => {
  const bases = library.map((kb) => ({
    ...kb,
    metadata: { rag_provider: kb.name === "英语" ? "llamaindex" : "pageindex-oss" },
  }));
  render(<Harness bases={bases} saved={["account:kb:生化", "英语"]} />);
  await openLibrary();
  fireEvent.click(row("细胞"));
  expect(screen.getByRole("status")).toHaveTextContent("英语 细胞");
});
