"use client";

import { browserStorage } from "@/shared/storage";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type {
  ChangeEvent,
  ClipboardEvent,
  KeyboardEvent,
  PointerEvent as ReactPointerEvent,
} from "react";
import {
  FileText,
  MessageSquare,
  Paperclip,
  Send,
  Square,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { learnerErrorText, learnerNotice } from "@/lib/learner-failure";
import AssistantResponse from "@/components/common/AssistantResponse";
import { useAppShell } from "@/context/AppShellContext";
import { getSession } from "@/lib/session-api";
import {
  ATTACHMENT_ACCEPT,
  classifyFile,
  unsupportedFileText,
  formatBytes,
} from "@/lib/doc-attachments";
import {
  attachmentRejectionText,
  readAttachmentFiles,
} from "@/features/chat/controllers/pending-attachments";
import { useAttachmentLimits } from "@/lib/attachment-limits";
import {
  extractBase64FromDataUrl,
  readFileAsDataUrl,
} from "@/lib/file-attachments";
import { shouldSubmitOnEnter } from "@/lib/composer-keyboard";
import { useImeComposing } from "@/lib/use-ime-composing";
import {
  hasPendingAskUser,
  openQuestionAnswer,
  REPLY_KEPT_FOR_NEWER_QUESTION,
  REPLY_LEFT_ATTACHMENTS,
  REPLY_SENT_AS_NEW_MESSAGE,
} from "@/lib/ask-user-state";
import { notify } from "@/lib/notifications";
import { SideChatAnswer, SideChatEndLine } from "@/features/chat/side-chat/SideChatAnswer";
import {
  emptySideChat,
  savedSideChat,
  SideChatRunner,
  type SideChatReply,
  type SideChatState,
} from "@/features/chat/side-chat/SideChatRunner";
import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import type { Page, Book } from "@/lib/book-types";
import Tooltip from "@/shared/ui/Tooltip";
import { UnifiedModelControl } from "@/components/common/UnifiedModelControl";
import { ResolvedModelBadge } from "@/components/common/ResolvedModelBadge";
import { messageResolvedModel, saveSessionModel } from "@/lib/resolved-model";
import type { LLMSelection } from "@/features/chat/model/protocol";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import { WorkspaceSourceStatus } from "@/components/workspaces/WorkspaceSourceStatus";

interface PendingAttachment {
  type: "image" | "file" | "pdf";
  filename: string;
  base64: string;
  mimeType: string;
  size: number;
}

export interface BookChatPanelProps {
  book: Book | null;
  page: Page | null;
  open: boolean;
  onClose: () => void;
  initialSessionId?: string | null;
  onSessionResolved?: (sessionId: string) => void;
}

function attachmentTypeFor(file: File): PendingAttachment["type"] | null {
  const kind = classifyFile(file);
  if (!kind) return null;
  if (kind === "image") return "image";
  return file.type === "application/pdf" ||
    file.name.toLowerCase().endsWith(".pdf")
    ? "pdf"
    : "file";
}

function outgoingAttachment(attachment: PendingAttachment) {
  return {
    type: attachment.type,
    filename: attachment.filename,
    base64: attachment.base64,
    mime_type: attachment.mimeType,
  };
}

function messageAttachment(attachment: PendingAttachment): MessageAttachment {
  return {
    type: attachment.type,
    filename: attachment.filename,
    base64: attachment.base64,
    mime_type: attachment.mimeType,
  };
}

export default function BookChatPanel({
  book,
  page,
  open,
  onClose,
  initialSessionId = null,
  onSessionResolved,
}: BookChatPanelProps) {
  const { t, i18n } = useTranslation();
  const { language: appLanguage } = useAppShell();
  const workspaceId = book?.content_workspace_id ?? activeWorkspaceId();
  const [chat, setChat] = useState<SideChatState>(emptySideChat);
  const { isStreaming: busy } = chat;
  const messages = useMemo(
    () => chat.messages.filter((message) => message.role !== "system"),
    [chat.messages],
  );
  const [input, setInput] = useState("");
  const [llmSelection, setLLMSelection] = useState<LLMSelection | null>(null);
  const [modelSaving, setModelSaving] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [modelError, setModelError] = useState("");
  const [width, setWidth] = useState(360);
  const [attachments, setAttachments] = useState<PendingAttachment[]>([]);
  const attachmentLimits = useAttachmentLimits();
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const sessionIdRef = useRef<string | null>(null);
  const runnerRef = useRef<SideChatRunner | null>(null);
  const onSessionResolvedRef = useRef(onSessionResolved);
  const scrollerRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null);
  const { isComposingRef, onCompositionStart, onCompositionEnd } =
    useImeComposing();

  useEffect(() => {
    const raw = browserStorage.readRaw("local", "deeptutor.bookChat.width");
    const parsed = Number(raw);
    if (Number.isFinite(parsed) && parsed >= 300 && parsed <= 720) {
      // Hydrate persisted panel width after the SSR-safe default render.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setWidth(parsed);
    }
  }, []);

  useEffect(() => {
    browserStorage.writeRaw("local", "deeptutor.bookChat.width", String(width));
  }, [width]);

  useEffect(() => {
    onSessionResolvedRef.current = onSessionResolved;
  }, [onSessionResolved]);

  const runner = useCallback((): SideChatRunner => {
    runnerRef.current ??= new SideChatRunner({
      onChange: setChat,
      onSession: (sessionId) => {
        sessionIdRef.current = sessionId;
        onSessionResolvedRef.current?.(sessionId);
      },
    });
    return runnerRef.current;
  }, []);

  useEffect(() => () => {
    runnerRef.current?.dispose();
    runnerRef.current = null;
  }, []);

  useEffect(() => {
    let cancelled = false;
    let settled = false;
    // The first turn creates its session server-side. Persisting that same id
    // back onto the book rerenders this component, but it is not a session
    // switch: resetting here would disconnect the turn before its reply arrives.
    if (initialSessionId && initialSessionId === sessionIdRef.current) return;
    runnerRef.current?.dispose();
    runnerRef.current = null;
    sessionIdRef.current = initialSessionId || null;
    // Reset local chat state when the backing page/session changes.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setChat(emptySideChat());
    setAttachments([]);
    setAttachmentError(null);
    setLLMSelection(null);
    setModelError("");
    setHistoryLoading(Boolean(open && initialSessionId));

    if (!open || !initialSessionId) return;
    void getSession(initialSessionId)
      .then((session) => {
        if (cancelled) return;
        setLLMSelection(session.preferences?.llm_selection ?? null);
        // An answer that is still being written goes on here.
        runner().restore(savedSideChat(initialSessionId, session));
      })
      .catch(() => {
        if (!cancelled) sessionIdRef.current = null;
      })
      .finally(() => {
        settled = true;
        if (!cancelled) setHistoryLoading(false);
      });

    return () => {
      cancelled = true;
      // This read is dropped, so the next one may not take it for done.
      if (!settled) sessionIdRef.current = null;
    };
  }, [book?.id, page?.id, initialSessionId, open, runner]);

  // Pin-to-bottom in layout phase (not in a post-paint effect): the
  // assignment lands before the browser commits the frame so the
  // viewer never sees the "new content at the old scrollTop" flash
  // that an ordinary ``useEffect`` would produce during fast streams.
  useLayoutEffect(() => {
    if (scrollerRef.current) {
      scrollerRef.current.scrollTop = scrollerRef.current.scrollHeight;
    }
  }, [messages]);

  function beginResize(event: ReactPointerEvent<HTMLDivElement>) {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    dragRef.current = { startX: event.clientX, startWidth: width };
  }

  function moveResize(event: ReactPointerEvent<HTMLDivElement>) {
    const drag = dragRef.current;
    if (!drag) return;
    setWidth(
      Math.max(300, Math.min(720, drag.startWidth + drag.startX - event.clientX)),
    );
  }

  function filterFiles(files: File[]): File[] {
    setAttachmentError(null);
    const currentTotal = attachments.reduce((sum, file) => sum + file.size, 0);
    let nextTotal = currentTotal;
    const accepted: File[] = [];
    for (const file of files) {
      const type = attachmentTypeFor(file);
      if (!type) {
        setAttachmentError(t(unsupportedFileText(file), { name: file.name }));
        continue;
      }
      if (file.size > attachmentLimits.maxFileBytes) {
        setAttachmentError(
          t("File is too large ({{size}}).", { size: formatBytes(file.size) }),
        );
        continue;
      }
      if (nextTotal + file.size > attachmentLimits.maxTotalBytes) {
        setAttachmentError(t("Attachments exceed the total upload limit."));
        continue;
      }
      nextTotal += file.size;
      accepted.push(file);
    }
    return accepted;
  }

  async function addFiles(files: File[]) {
    const accepted = filterFiles(files);
    if (!accepted.length) return;
    const { attachments: next, rejected } = await readAttachmentFiles(
      accepted,
      async (file) => {
        const dataUrl = await readFileAsDataUrl(file);
        return {
          type: attachmentTypeFor(file) || "file",
          filename: file.name,
          base64: extractBase64FromDataUrl(dataUrl),
          mimeType: file.type || "application/octet-stream",
          size: file.size,
        } satisfies PendingAttachment;
      },
    );
    if (rejected.length) setAttachmentError(attachmentRejectionText(rejected, t));
    setAttachments((prev) => [...prev, ...next]);
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files || []);
    if (picked.length) void addFiles(picked);
    event.target.value = "";
  }

  function handlePaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = Array.from(event.clipboardData.files || []);
    if (!files.length) return;
    event.preventDefault();
    void addFiles(files);
  }

  // A turn that waits for an answer is still running, but typing is exactly
  // how it goes on.
  const awaitingReply = useMemo(
    () => busy && hasPendingAskUser(messages[messages.length - 1]?.events),
    [busy, messages],
  );
  const sendable = awaitingReply
    ? Boolean(input.trim())
    : !busy && (Boolean(input.trim()) || attachments.length > 0);

  async function reply(text: string) {
    setInput("");
    try {
      if (await runner().reply({ text })) {
        if (attachments.length > 0) notify(t(REPLY_LEFT_ATTACHMENTS), { tone: "info" });
        return;
      }
    } catch {
      setInput(text);
      notify(learnerNotice("answer_confirm", i18n?.language), { tone: "info" });
      return;
    }
    // The question no longer waits. What the reader wrote is not lost.
    if (ask(text)) {
      notify(t(REPLY_SENT_AS_NEW_MESSAGE));
      return;
    }
    setInput(text);
    notify(t(REPLY_KEPT_FOR_NEWER_QUESTION), { tone: "info" });
  }

  /** The card of a turn that is over sends its answer as the next question. */
  async function answerCard(answer: SideChatReply): Promise<boolean> {
    const text = busy ? null : openQuestionAnswer(
      messages[messages.length - 1]?.events, answer.answers ?? [], t("Skip this question and go on."));
    return text ? ask(text) : runner().reply(answer);
  }

  function send() {
    const text = input.trim();
    if (!sendable || modelSaving || historyLoading) return;
    if (awaitingReply) {
      void reply(text);
      return;
    }
    if (ask(text)) setInput("");
  }

  function ask(text: string): boolean {
    if (!book || !page) return false;
    const userContent =
      text ||
      (attachments.some((item) => item.type === "image")
        ? t(
            "Please analyze the attached image(s) using this chapter as context.",
          )
        : t("Please use the attached file(s) and this chapter as context."));
    const sent = runner().ask({
      type: "start_turn",
      content: userContent,
      workspace_id: workspaceId,
      llm_selection: llmSelection,
      capability: "chat",
      // No `tools` field: the backend back-fills the reader's own Settings
      // selection when it is absent (turn_runtime treats an explicit list —
      // including []) as a deliberate override), and `rag` mounts itself from
      // `knowledge_bases`. Pinning ["rag"] here disabled every other tool the
      // reader had switched on.
      knowledge_bases: book.knowledge_bases || [],
      attachments: attachments.map(outgoingAttachment),
      // The book, not the UI chrome, decides the language of this conversation.
      language: book.language || appLanguage,
      book_references: [{ book_id: book.id, page_ids: [page.id] }],
    }, { role: "user", content: userContent, attachments: attachments.map(messageAttachment) });
    if (!sent) return false;
    setAttachments([]);
    setAttachmentError(null);
    return true;
  }

  async function changeModel(selection: LLMSelection | null) {
    const sessionId = sessionIdRef.current;
    setModelError("");
    if (!sessionId) {
      setLLMSelection(selection);
      return;
    }
    setModelSaving(true);
    try {
      await saveSessionModel(sessionId, selection);
      if (sessionIdRef.current === sessionId) setLLMSelection(selection);
    } catch (reason) {
      if (sessionIdRef.current === sessionId) {
        setModelError(learnerErrorText(reason, "model_save", i18n?.language));
      }
    } finally {
      setModelSaving(false);
    }
  }

  if (!open) return null;

  return (
    <aside
      className="relative flex h-full shrink-0 flex-col border-l border-[var(--border)] bg-[var(--card)]/40 backdrop-blur"
      style={{ width }}
    >
      <div className="absolute inset-y-0 left-0 z-10 flex w-2">
        <Tooltip label={t("Drag to resize")}>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={t("Drag to resize")}
            aria-valuemin={300}
            aria-valuemax={720}
            aria-valuenow={width}
            tabIndex={0}
            onPointerDown={beginResize}
            onPointerMove={moveResize}
            onPointerUp={() => {
              dragRef.current = null;
            }}
            onPointerCancel={() => {
              dragRef.current = null;
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                event.preventDefault();
                setWidth((current) =>
                  Math.max(
                    300,
                    Math.min(720, current + (event.key === "ArrowLeft" ? 16 : -16)),
                  ),
                );
              } else if (event.key === "Home" || event.key === "End") {
                event.preventDefault();
                setWidth(event.key === "Home" ? 300 : 720);
              }
            }}
            className="h-full w-2 cursor-col-resize touch-none bg-transparent transition-colors hover:bg-[var(--primary)]/30 focus-visible:bg-[var(--primary)]/30 focus-visible:outline-2 focus-visible:outline-[var(--primary)]"
          />
        </Tooltip>
      </div>
      <header className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-sm font-medium text-[var(--foreground)]">
            <MessageSquare className="h-4 w-4 text-[var(--primary)]" />
            {t("Page Chat")}
          </div>
          {page?.title && (
            <div className="mt-1 truncate text-[11px] text-[var(--muted-foreground)]">
              {t("Context")}: {page.title}
            </div>
          )}
        </div>
        <button
          onClick={onClose}
          className="rounded p-1 text-[var(--muted-foreground)] hover:bg-[var(--background)] hover:text-[var(--foreground)]"
        >
          <X className="h-4 w-4" />
        </button>
      </header>

      <div
        ref={scrollerRef}
        data-chat-scroll-root="true"
        className="flex-1 overflow-y-auto px-4 py-3"
      >
        {messages.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--background)]/50 p-4 text-xs leading-5 text-[var(--muted-foreground)]">
            {t(
              "Ask a question about this page. The current chapter content is sent to the assistant automatically.",
            )}
          </div>
        ) : (
          <div className="space-y-3">
            {messages.map((m, i) => (
              <div
                key={i}
                className={
                  m.role === "user" ? "flex justify-end" : "flex justify-start"
                }
              >
                <div
                  className={
                    m.role === "user"
                      ? "max-w-[82%] rounded-2xl rounded-tr-sm bg-[var(--primary)] px-3 py-2 text-sm text-[var(--primary-foreground)] shadow-sm"
                      : "max-w-[88%] rounded-2xl rounded-tl-sm bg-[var(--background)] px-3 py-2 text-sm text-[var(--foreground)] shadow-sm"
                  }
                >
                  {m.role === "user" && (
                    <div className="mb-1 text-right text-[10px] font-medium uppercase tracking-wide opacity-75">
                      {t("You")}
                    </div>
                  )}
                  {m.attachments?.length ? (
                    <div className="mb-2 flex flex-wrap justify-end gap-1.5">
                      {m.attachments.map((attachment, idx) => (
                        <span
                          key={`${attachment.filename || idx}-${idx}`}
                          className="inline-flex max-w-full items-center gap-1 rounded-lg bg-black/10 px-2 py-1 text-[10px]"
                        >
                          <FileText className="h-3 w-3 shrink-0" />
                          <span className="truncate">
                            {attachment.filename || t("Attachment")}
                          </span>
                        </span>
                      ))}
                    </div>
                  ) : null}
                  {m.role === "assistant" ? (
                    <>
                    <SideChatAnswer
                      message={m}
                      isStreaming={busy && i === messages.length - 1}
                      isLast={i === messages.length - 1}
                      renderText={(text) => (
                        <AssistantResponse
                          content={text}
                          language={book?.language || appLanguage}
                          className="text-sm leading-relaxed"
                        />
                      )}
                      onSubmitUserReply={answerCard}
                    />
                    <ResolvedModelBadge value={messageResolvedModel(m)} className="mt-2" />
                    </>
                  ) : (
                    <div className="whitespace-pre-wrap break-words">
                      {m.content}
                    </div>
                  )}
                </div>
              </div>
            ))}
            {!busy && (
              <SideChatEndLine
                end={chat.end}
                language={appLanguage}
                onRetry={runnerRef.current?.canRetry ? () => runner().retry() : undefined}
              />
            )}
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
        // Room below for the small report button in the corner of the window.
        className="border-t border-[var(--border)] p-3 pb-10"
      >
        <div className="mb-2">
          <WorkspaceSourceStatus workspaceId={workspaceId} compact />
          <UnifiedModelControl
            value={llmSelection}
            onChange={(selection) => void changeModel(selection)}
            surface="book_chat"
            label={t("Page Q&A model")}
            disabled={busy || modelSaving || historyLoading}
          />
          {modelError && <p role="alert" className="mt-1 text-xs text-red-500">{modelError}</p>}
        </div>
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={ATTACHMENT_ACCEPT}
          onChange={handleFileInputChange}
          className="hidden"
          aria-hidden="true"
          tabIndex={-1}
        />
        {attachments.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1.5">
            {attachments.map((attachment, index) => (
              <span
                key={`${attachment.filename}-${index}`}
                className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-[11px] text-[var(--foreground)]"
              >
                <FileText className="h-3 w-3 shrink-0 text-[var(--muted-foreground)]" />
                <span className="truncate">{attachment.filename}</span>
                <button
                  type="button"
                  onClick={() =>
                    setAttachments((prev) => prev.filter((_, i) => i !== index))
                  }
                  className="opacity-60 hover:opacity-100"
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        )}
        {attachmentError && (
          <div className="mb-2 text-[11px] text-red-500">{attachmentError}</div>
        )}
        <div className="flex items-end gap-2 rounded-2xl border border-[var(--border)] bg-[var(--background)] px-2 py-2 focus-within:border-[var(--primary)]/50 focus-within:ring-2 focus-within:ring-[var(--primary)]/10">
          <Tooltip label={t("Attach files")}>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="mb-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              aria-label={t("Attach files")}
            >
              <Paperclip className="h-4 w-4" />
            </button>
          </Tooltip>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={t("Ask about this page…")}
            rows={1}
            onPaste={handlePaste}
            onCompositionStart={onCompositionStart}
            onCompositionEnd={onCompositionEnd}
            onKeyDown={(e: KeyboardEvent<HTMLTextAreaElement>) => {
              if (shouldSubmitOnEnter(e, isComposingRef.current)) {
                e.preventDefault();
                send();
              }
            }}
            className="max-h-32 min-h-8 flex-1 resize-none bg-transparent px-1 py-1.5 text-sm text-[var(--foreground)] outline-none placeholder:text-[var(--muted-foreground)]"
          />
          {busy && (
            <Tooltip label={t("Stop generating")}>
              <button
                type="button"
                onClick={() => runner().stop()}
                aria-label={t("Stop generating")}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--primary)] text-[var(--primary-foreground)]"
              >
                <Square className="h-3.5 w-3.5 fill-current" />
              </button>
            </Tooltip>
          )}
          {(!busy || awaitingReply) && (
            <button
              type="submit"
              aria-label={t("Send")}
              disabled={!sendable || modelSaving || historyLoading || !book || !page}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[var(--primary)] text-[var(--primary-foreground)] transition-opacity disabled:opacity-50"
            >
              <Send className="h-4 w-4" />
            </button>
          )}
        </div>
      </form>
    </aside>
  );
}
