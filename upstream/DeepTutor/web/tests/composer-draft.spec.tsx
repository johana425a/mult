import { useRef } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MessageSquare } from "lucide-react";

import ChatComposer from "@/components/chat/home/ChatComposer";
import type { CapabilityDef } from "@/features/capabilities/presentation";
import { sessionSubmissionBlocked } from "@/lib/session-load";
import { heldDrafts } from "@/lib/workspace-drafts";

const drafts = vi.hoisted(() => ({
  read: vi.fn<(workspaceId?: string, pathname?: string) => Promise<unknown>>(),
  save: vi.fn<(draft: unknown, workspaceId?: string, pathname?: string) => Promise<void>>(),
}));

vi.mock("@/lib/workspace-drafts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/workspace-drafts")>()),
  readWorkspaceDraft: drafts.read,
  saveWorkspaceDraft: drafts.save,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const activeCap: CapabilityDef = {
  value: "",
  label: "Chat",
  description: "Flexible conversation with any tool",
  icon: MessageSquare,
  allowedTools: [],
};

// Drop queued once-mocks so a test whose re-read never happens (e.g. on the
// pre-fix code, where the switch chain rejects first) cannot leak its
// responses into the next test.
beforeEach(() => {
  drafts.read.mockReset();
  drafts.save.mockReset();
  heldDrafts.clear();
});

type HarnessProps = {
  onSend?: (content: string) => void;
  onStop?: () => void;
  submissionBlocked?: boolean;
  streaming?: boolean;
  waiting?: boolean;
  capabilities?: CapabilityDef[];
  conversationId?: string | null;
  onAddFiles?: (files: File[]) => void;
  prefillInputRef?: React.MutableRefObject<((text: string) => void) | null>;
};

function Harness({
  onSend = () => {}, onStop = () => {}, submissionBlocked = false, streaming = false, waiting = false,
  capabilities, conversationId, onAddFiles = () => {}, prefillInputRef,
}: HarnessProps) {
  const composerRef = useRef<HTMLDivElement>(null);
  const capMenuRef = useRef<HTMLDivElement>(null);
  const capBtnRef = useRef<HTMLButtonElement>(null);
  const spaceMenuRef = useRef<HTMLDivElement>(null);
  const spaceBtnRef = useRef<HTMLButtonElement>(null);
  const dragCounter = useRef(0);
  return (
    <ChatComposer
      composerRef={composerRef}
      capMenuRef={capMenuRef}
      capBtnRef={capBtnRef}
      spaceMenuRef={spaceMenuRef}
      spaceBtnRef={spaceBtnRef}
      dragCounter={dragCounter}
      dragging={false}
      capMenuOpen={Boolean(capabilities)}
      spaceMenuOpen={false}
      hasMessages={false}
      attachments={[]}
      attachmentError={null}
      activeCap={activeCap}
      knowledgeBases={[]}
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
      selectedKnowledgeBases={[]}
      isStreaming={streaming}
      awaitingUserReply={waiting}
      submissionBlocked={submissionBlocked}
      isVisualizeMode={false}
      capabilities={capabilities ?? [activeCap]}
      onSetCapMenuOpen={() => {}}
      onSetSpaceMenuOpen={() => {}}
      onKnowledgeBasesChange={() => {}}
      onSelectLLM={() => {}}
      onSelectNotebookPicker={() => {}}
      onSelectBookPicker={() => {}}
      onSelectHistoryPicker={() => {}}
      onSelectAgentsPicker={() => {}}
      onSelectQuestionBankPicker={() => {}}
      onSelectPersonaPicker={() => {}}
      onSelectMemoryPicker={() => {}}
      onClearPersona={() => {}}
      onToggleMemoryFile={() => {}}
      onSend={onSend}
      onRemoveAttachment={() => {}}
      onRemoveHistory={() => {}}
      onRemoveAgent={() => {}}
      onRemoveBookReference={() => {}}
      onRemoveNotebook={() => {}}
      onRemoveQuestion={() => {}}
      onDragEnter={() => {}}
      onDragLeave={() => {}}
      onDragOver={() => {}}
      onDrop={() => {}}
      onPaste={() => {}}
      onAddFiles={onAddFiles}
      onSelectCapability={() => {}}
      onCancelStreaming={onStop}
      conversationId={conversationId}
      prefillInputRef={prefillInputRef}
    />
  );
}

function switchWorkspace(): Promise<void>[] {
  const pending: Promise<void>[] = [];
  act(() => {
    window.dispatchEvent(
      new CustomEvent<Promise<void>[]>("deeptutor:before-workspace-switch", {
        detail: pending,
      }),
    );
  });
  return pending;
}

it("keeps the workspace switch usable when restore failed and nothing new was typed", async () => {
  drafts.read.mockRejectedValue(new Error("indexeddb unavailable"));
  drafts.save.mockResolvedValue(undefined);
  render(<Harness />);

  const pending = switchWorkspace();

  await expect(Promise.all(pending)).resolves.toBeDefined();
  expect(drafts.save).not.toHaveBeenCalled();
});

it("saves newly typed text merged with the stored draft when switching after a failed restore", async () => {
  drafts.read
    .mockRejectedValueOnce(new Error("indexeddb unavailable"))
    .mockResolvedValueOnce({ text: "stored draft", attachments: [] });
  drafts.save.mockResolvedValue(undefined);
  render(<Harness />);
  await act(async () => {});

  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "typed after failure" },
  });
  const pending = switchWorkspace();

  await expect(Promise.all(pending)).resolves.toBeDefined();
  expect(drafts.save).toHaveBeenCalledTimes(1);
  expect(drafts.save).toHaveBeenCalledWith(
    { text: "stored draft\ntyped after failure", attachments: [] },
    "",
    "/",
  );
});

it("keeps typed text on a retried switch after the first merge save failed", async () => {
  drafts.read
    .mockRejectedValueOnce(new Error("indexeddb unavailable"))
    .mockResolvedValueOnce(undefined);
  drafts.save
    .mockRejectedValueOnce(new Error("QuotaExceededError"))
    .mockResolvedValue(undefined);
  render(<Harness />);
  await act(async () => {});

  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "typed after failure" },
  });
  let pending = switchWorkspace();
  await expect(Promise.all(pending)).rejects.toBeDefined();

  pending = switchWorkspace();
  await expect(Promise.all(pending)).resolves.toBeDefined();
  expect(drafts.save).toHaveBeenCalledTimes(2);
  expect(drafts.save).toHaveBeenLastCalledWith(
    { text: "typed after failure", attachments: [] },
    "",
    "/",
  );
});

it("keeps typed text when the stored draft has attachments but no text", async () => {
  const storedAttachments = [
    { filename: "notes.pdf", base64: "Zm9v", mimeType: "application/pdf" },
  ];
  drafts.read
    .mockRejectedValueOnce(new Error("indexeddb unavailable"))
    .mockResolvedValueOnce({ text: "", attachments: storedAttachments });
  drafts.save.mockResolvedValue(undefined);
  render(<Harness />);
  await act(async () => {});

  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "typed after failure" },
  });
  const pending = switchWorkspace();

  await expect(Promise.all(pending)).resolves.toBeDefined();
  expect(drafts.save).toHaveBeenCalledTimes(1);
  expect(drafts.save).toHaveBeenCalledWith(
    { text: "typed after failure", attachments: storedAttachments },
    "",
    "/",
  );
});

it("rejects the switch when a re-read of the stored draft still fails after new input", async () => {
  drafts.read.mockRejectedValue(new Error("indexeddb unavailable"));
  drafts.save.mockResolvedValue(undefined);
  render(<Harness />);
  await act(async () => {});

  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "typed after failure" },
  });
  const pending = switchWorkspace();

  await expect(Promise.all(pending)).rejects.toBeDefined();
  expect(drafts.save).not.toHaveBeenCalled();
});

it("does not clear the stored draft when the user sends text after a failed restore", async () => {
  drafts.read.mockRejectedValue(new Error("indexeddb unavailable"));
  drafts.save.mockResolvedValue(undefined);
  const onSend = vi.fn();
  render(<Harness onSend={onSend} />);
  await act(async () => {});

  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: "typed after failed restore" } });
  fireEvent.keyDown(input, { key: "Enter" });

  expect(onSend).toHaveBeenCalledWith("typed after failed restore");
  expect(drafts.save).not.toHaveBeenCalled();
});

it("blocks a URL session before selection and after load failure, without blocking a new chat", () => {
  expect(sessionSubmissionBlocked("old", null, false, false)).toBe(true);
  expect(sessionSubmissionBlocked("old", "different", false, false)).toBe(true);
  expect(sessionSubmissionBlocked("old", "old", true, false)).toBe(true);
  expect(sessionSubmissionBlocked("old", "old", false, true)).toBe(true);
  expect(sessionSubmissionBlocked("old", "old", false, false)).toBe(false);
  expect(sessionSubmissionBlocked(null, null, false, false)).toBe(false);
});

it("keeps typed text while history restores, then sends exactly once", async () => {
  drafts.read.mockResolvedValue(undefined);
  drafts.save.mockResolvedValue(undefined);
  const onSend = vi.fn();
  const view = render(<Harness onSend={onSend} submissionBlocked />);
  await act(async () => {});
  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: "draft while opening old chat" } });
  expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onSend).not.toHaveBeenCalled();
  expect(input).toHaveValue("draft while opening old chat");
  expect(drafts.save).not.toHaveBeenCalledWith({ text: "", attachments: [] });
  view.rerender(<Harness onSend={onSend} submissionBlocked={false} />);
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(onSend).toHaveBeenCalledTimes(1);
  expect(onSend).toHaveBeenCalledWith("draft while opening old chat");
  expect(input).toHaveValue("");
});

it("still saves the composer content on workspace switch after a successful restore", async () => {
  drafts.read.mockResolvedValue(undefined);
  drafts.save.mockResolvedValue(undefined);
  render(<Harness />);

  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "saved on switch" },
  });
  const pending = switchWorkspace();

  await expect(Promise.all(pending)).resolves.toBeDefined();
  expect(drafts.save).toHaveBeenCalledWith(
    { text: "saved on switch", attachments: [] },
    "",
    "/",
  );
});

it("lets a turn that waits for an answer be answered with Enter, or stopped", async () => {
  drafts.read.mockResolvedValue(undefined);
  drafts.save.mockResolvedValue(undefined);
  const onSend = vi.fn();
  const onStop = vi.fn();
  render(<Harness onSend={onSend} onStop={onStop} streaming waiting />);
  await act(async () => {});

  fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
  expect(onStop).toHaveBeenCalledTimes(1);

  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: "Start with transport" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onSend).toHaveBeenCalledWith("Start with transport");
  expect(onStop).toHaveBeenCalledTimes(1);
});

it("puts a text into the box without dropping what the learner typed", async () => {
  drafts.read.mockResolvedValue(undefined);
  drafts.save.mockResolvedValue(undefined);
  const prefill: { current: ((text: string) => void) | null } = { current: null };
  render(<Harness prefillInputRef={prefill} streaming />);
  await act(async () => {});
  const input = screen.getByRole("textbox");

  act(() => prefill.current?.("Explain this passage"));
  expect(input).toHaveValue("Explain this passage");

  fireEvent.change(input, { target: { value: "half a question" } });
  act(() => prefill.current?.("Explain this passage"));
  act(() => prefill.current?.("Explain this passage"));
  expect(input).toHaveValue("Explain this passage\nhalf a question");
});

it("keeps the further capabilities open for a learner who clicks to see them", () => {
  // Hovering opened them, and the click that followed closed them again.
  drafts.read.mockResolvedValue(null);
  const solve: CapabilityDef = { ...activeCap, value: "deep_solve", label: "Solve", secondary: true };
  render(<Harness capabilities={[activeCap, solve]} />);
  const more = screen.getByRole("button", { name: /More Capabilities/ });
  fireEvent.mouseEnter(more.parentElement!);
  fireEvent.focus(more);
  fireEvent.click(more);
  expect(more.getAttribute("aria-expanded")).toBe("true");
  fireEvent.mouseLeave(more.parentElement!);
  expect(more.getAttribute("aria-expanded")).toBe("false");
});

describe("the unsent message of a conversation", () => {
  const stored = new Map<string, { text: string }>();
  const box = () => screen.getByRole("textbox");
  const type = (value: string) => fireEvent.change(box(), { target: { value } });
  const opened = async (conversationId: string | null, onSend?: (content: string) => void) => {
    const view = render(<Harness conversationId={conversationId} onSend={onSend} />);
    await act(async () => {});
    return view;
  };
  const written = () => act(async () => { await vi.advanceTimersByTimeAsync(1000); });

  beforeEach(() => {
    vi.useFakeTimers();
    stored.clear();
    drafts.read.mockImplementation(async (workspaceId, pathname) =>
      stored.get(`${workspaceId}${pathname}`),
    );
    drafts.save.mockImplementation(async (draft, workspaceId, pathname) => {
      stored.set(`${workspaceId}${pathname}`, draft as { text: string });
    });
  });
  afterEach(() => vi.useRealTimers());

  it("survives the page that the first message replaces, cursor included", async () => {
    // `/chat` becomes `/chat/<id>` while the learner types the next message.
    const first = await opened(null);
    act(() => box().focus());
    type("next quest");
    first.rerender(<Harness conversationId="c1" />);
    await act(async () => {});
    type("next questi");
    first.unmount();
    render(<Harness conversationId="c1" />);
    // At once: the next key must find both the text and the cursor.
    expect(box()).toHaveValue("next questi");
    expect(box()).toHaveFocus();
    await written();
    expect(box()).toHaveValue("next questi");
    expect(stored.get("/")?.text).toBe("");
  });

  it("keeps the cursor when nothing was typed yet", async () => {
    const first = await opened("c1");
    act(() => box().focus());
    first.unmount();
    render(<Harness conversationId="c1" />);
    expect(box()).toHaveFocus();
  });

  it("is there again after a look at another conversation, and only there", async () => {
    const one = await opened("c1");
    type("half a sentence");
    one.unmount();
    const other = await opened("c2");
    expect(box()).toHaveValue("");
    other.unmount();
    await opened("c1");
    expect(box()).toHaveValue("half a sentence");
  });

  it("is there again after a reload", async () => {
    const one = await opened("c1");
    type("half a sentence");
    await written();
    one.unmount();
    heldDrafts.clear();
    await opened("c1");
    expect(box()).toHaveValue("half a sentence");
  });

  it("does not come back once it was sent", async () => {
    const onSend = vi.fn();
    const one = await opened("c1", onSend);
    type("a whole sentence");
    fireEvent.keyDown(box(), { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("a whole sentence");
    await written();
    one.unmount();
    const again = await opened("c1");
    expect(box()).toHaveValue("");
    again.unmount();
    heldDrafts.clear();
    await opened("c1");
    expect(box()).toHaveValue("");
  });

  it("loses neither text when the learner leaves before the stored one arrived", async () => {
    stored.set("/conversation/c1", { text: "older", attachments: [] } as never);
    let answer!: (value: unknown) => void;
    drafts.read.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    const one = render(<Harness conversationId="c1" />);
    type("newer");
    one.unmount();
    answer(stored.get("/conversation/c1"));
    await written();
    await opened("c1");
    expect(box()).toHaveValue("older\nnewer");
  });

  it("keeps a file that was still being read when the learner went on", async () => {
    stored.set("/conversation/c1", {
      text: "look at this",
      attachments: [{ filename: "notes.txt", base64: "S20=", mimeType: "text/plain" }],
    } as never);
    const names: string[][] = [];
    // The composer never finishes reading the file on the first visit.
    const visit = async () => {
      const view = render(
        <Harness conversationId="c1" onAddFiles={(files) => names.push(files.map((file) => file.name))} />,
      );
      await written();
      return view;
    };
    (await visit()).unmount();
    await visit();
    expect(names).toEqual([["notes.txt"], ["notes.txt"]]);
    expect(stored.get("/conversation/c1")).toMatchObject({
      text: "look at this", attachments: [{ filename: "notes.txt" }],
    });
  });
});
