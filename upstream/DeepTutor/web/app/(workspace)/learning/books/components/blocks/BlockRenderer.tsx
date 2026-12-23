"use client";

import { useEffect, useState } from "react";
import {
  Info,
  Loader2,
  Pencil,
  RefreshCw,
  Trash2,
  ArrowUp,
  ArrowDown,
  Replace,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { blockFailureReason } from "@/lib/book-errors";
import { learnerActionNotice } from "@/lib/learner-failure";
import type { Block, BlockType, QuizAttempt } from "@/lib/book-types";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import { PartBoundary } from "@/shared/ui/PartBoundary";
import Tooltip from "@/shared/ui/Tooltip";
import { ResolvedModelBadge } from "@/components/common/ResolvedModelBadge";

import { BlockOrigin } from "../WrittenFrom";
import BlockBodyEditor from "./BlockBodyEditor";
import TextBlock from "./TextBlock";
import CalloutBlock from "./CalloutBlock";
import QuizBlock, { type QuizAttemptArgs } from "./QuizBlock";
import UserNoteBlock from "./UserNoteBlock";
import FigureBlock from "./FigureBlock";
import InteractiveBlock from "./InteractiveBlock";
import AnimationBlock from "./AnimationBlock";
import CodeBlock from "./CodeBlock";
import TimelineBlock from "./TimelineBlock";
import FlashCardsBlock from "./FlashCardsBlock";
import DeepDiveBlock from "./DeepDiveBlock";
import ConceptGraphBlock from "./ConceptGraphBlock";
import SectionBlock from "./SectionBlock";
import PlaceholderBlock from "./PlaceholderBlock";

// How long a destructive control stays armed before it forgets.
const CONFIRM_WINDOW_MS = 3500;

// Blocks that are a single run of prose, so a plain text box can edit them
// without destroying structure the renderer depends on. Mirrors
// `_EDITABLE_BLOCK_TYPES` on the backend.
const EDITABLE_BODY_TYPES: BlockType[] = ["text", "callout"];

/** Where a block keeps its prose — `text` blocks use both keys, historically. */
function bodyKeyFor(block: Block): "body" | "content" {
  return block.type === "text" && "content" in (block.payload || {})
    ? "content"
    : "body";
}

const CHANGEABLE_TYPES: BlockType[] = [
  "text",
  "section",
  "callout",
  "quiz",
  "code",
  "timeline",
  "flash_cards",
  "figure",
  "interactive",
  "animation",
  "deep_dive",
];

export interface BlockRendererProps {
  block: Block;
  onRegenerate?: (block: Block) => void;
  onDelete?: (block: Block) => void;
  onMove?: (block: Block, direction: "up" | "down") => void;
  onChangeType?: (block: Block, newType: BlockType) => void;
  /** Types this build cannot generate, left out of "Change type". */
  unavailableTypes?: readonly BlockType[];
  onDeepDive?: (topic: string, blockId: string) => Promise<void> | void;
  onOpenPage?: (pageId: string) => void;
  onQuizAttempt?: (block: Block, args: QuizAttemptArgs) => void;
  onRequestSupplement?: (block: Block) => void;
  supplementing?: boolean;
  /** Previous quiz answers, passed through to `QuizBlock`. */
  attempts?: QuizAttempt[];
  /** Save edited prose. Omit to render the block read-only. */
  onUpdateBody?: (block: Block, body: string) => Promise<void> | void;
  pendingDeepDiveTopic?: string | null;
  bookId?: string;
  /** Somebody else made the book, and its materials are not here. */
  shared?: boolean;
  /** The head of the page has said it for all of its blocks. */
  originSaid?: boolean;
  currentPageId?: string;
  bookLanguage?: string;
}

export default function BlockRenderer({
  block,
  onRegenerate,
  onDelete,
  onMove,
  onChangeType,
  unavailableTypes,
  onDeepDive,
  onOpenPage,
  onQuizAttempt,
  onRequestSupplement,
  supplementing = false,
  attempts,
  onUpdateBody,
  pendingDeepDiveTopic,
  bookId,
  shared = false,
  originSaid = false,
  currentPageId,
  bookLanguage,
}: BlockRendererProps) {
  const { t, i18n } = useTranslation();
  const [showTypeMenu, setShowTypeMenu] = useState(false);
  const [editingBody, setEditingBody] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  // The delete control lives in a toolbar that only exists while the pointer is
  // over the block. Auto-disarm so an armed state can never outlive the
  // interaction that created it and surprise the next click.
  useEffect(() => {
    if (!confirmDelete) return;
    const timer = setTimeout(() => setConfirmDelete(false), CONFIRM_WINDOW_MS);
    return () => clearTimeout(timer);
  }, [confirmDelete]);

  if (block.status === "pending" || block.status === "generating") {
    return (
      <div className="flex items-center gap-2 rounded-2xl border border-dashed border-[var(--border)] bg-[var(--card)] px-4 py-3 text-sm text-[var(--muted-foreground)]">
        <Loader2 className="h-4 w-4 animate-spin" />
        <span>{t("Generating {{type}}…", { type: t(block.type) })}</span>
      </div>
    );
  }
  if (block.status === "error") {
    // Calm, never raw (ADR 0016): the block simply hasn't been written yet,
    // and Retry writes it again. When the model is the reason, the reader is
    // told it: with an empty account no Retry helps. The server's own text
    // stays in the block's metadata for diagnostics only.
    return (
      <div
        data-block-incomplete="true"
        className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--muted)]/40 px-4 py-3 text-sm text-[var(--foreground)]"
      >
        <div className="mb-1 flex items-center gap-2 font-medium">
          <Info className="h-4 w-4 text-[var(--muted-foreground)]" />
          {t(block.type)}
        </div>
        <div className="text-xs text-[var(--muted-foreground)]">
          {blockFailureReason(block) || learnerActionNotice("generate", i18n?.language)}
        </div>
        {onRegenerate && (
          <button
            onClick={() => onRegenerate(block)}
            className="mt-2 inline-flex rounded-md border border-[var(--border)] px-2 py-1 text-xs font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
          >
            {t("Retry")}
          </button>
        )}
      </div>
    );
  }

  let body: React.ReactNode;
  switch (block.type) {
    case "text":
      body = <TextBlock block={block} />;
      break;
    case "section":
      body = <SectionBlock block={block} />;
      break;
    case "callout":
      body = <CalloutBlock block={block} />;
      break;
    case "quiz":
      body = (
        <QuizBlock
          block={block}
          onAttempt={onQuizAttempt}
          attempts={attempts}
          onRequestSupplement={
            onRequestSupplement ? () => onRequestSupplement(block) : undefined
          }
          supplementing={supplementing}
        />
      );
      break;
    case "user_note":
      body = (
        <UserNoteBlock
          block={block}
          onSave={
            onUpdateBody ? (value) => onUpdateBody(block, value) : undefined
          }
          // A note the reader just inserted is empty by definition — drop
          // them straight into it rather than making them find the pencil.
          autoEdit={!String(block.payload?.body || "").trim()}
        />
      );
      break;
    case "figure":
      body = <FigureBlock block={block} />;
      break;
    case "interactive":
      body = <InteractiveBlock block={block} />;
      break;
    case "animation":
      body = <AnimationBlock block={block} />;
      break;
    case "code":
      body = <CodeBlock block={block} />;
      break;
    case "timeline":
      body = <TimelineBlock block={block} />;
      break;
    case "flash_cards":
      body = <FlashCardsBlock block={block} />;
      break;
    case "deep_dive":
      body = (
        <DeepDiveBlock
          block={block}
          onDeepDive={onDeepDive}
          onOpenPage={onOpenPage}
          pendingTopic={pendingDeepDiveTopic}
        />
      );
      break;
    case "concept_graph":
      body = (
        <ConceptGraphBlock
          block={block}
          bookId={bookId}
          currentPageId={currentPageId}
          language={bookLanguage}
        />
      );
      break;
    default:
      body = <PlaceholderBlock block={block} />;
  }

  const canEditBody =
    !!onUpdateBody && EDITABLE_BODY_TYPES.includes(block.type);
  const currentBody = String(
    (block.payload as Record<string, unknown> | undefined)?.[
      bodyKeyFor(block)
    ] ?? "",
  );

  if (editingBody && onUpdateBody) {
    body = (
      <BlockBodyEditor
        initialValue={currentBody}
        onSave={async (value) => {
          await onUpdateBody(block, value);
          setEditingBody(false);
        }}
        onCancel={() => setEditingBody(false)}
      />
    );
  }

  const hasActions =
    !!onRegenerate || !!onDelete || !!onMove || !!onChangeType || canEditBody;

  const bridgeText = String(
    (block.payload as Record<string, unknown> | undefined)?.bridge_text ?? "",
  ).trim();
  const showBridge = bridgeText.length > 0;
  // Written again without success: this is still the earlier version.
  const keptEarlierVersion = Boolean(block.metadata?.failure);

  return (
    <div className="group relative" data-block-id={block.id}>
      {block.type !== "user_note" && block.type !== "concept_graph" && (
        // The overview is put together without a model: nothing to name there.
        <ResolvedModelBadge value={block.metadata?.resolved_model} showUnknown={false} className="mb-2" />
      )}
      {keptEarlierVersion && (
        <div
          data-block-kept="true"
          className="mb-2 flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]"
        >
          <Info className="h-3.5 w-3.5 shrink-0" />
          {t("It could not be written again, so this is still the earlier version.")}{" "}
          {blockFailureReason(block)}
        </div>
      )}
      {showBridge && (
        <div className="mb-3 text-[var(--foreground)]">
          <MarkdownRenderer content={bridgeText} variant="prose" />
        </div>
      )}
      {hasActions && (
        <div className="pointer-events-none absolute -top-3 right-2 z-10 flex translate-y-1 items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--card)] px-1 py-0.5 text-[var(--muted-foreground)] opacity-0 shadow-sm transition group-hover:translate-y-0 group-hover:opacity-100 group-focus-within:translate-y-0 group-focus-within:opacity-100">
          {onMove && (
            <>
              <Tooltip label={t("Move up")}>
                <button
                  onClick={() => onMove(block, "up")}
                  aria-label={t("Move up")}
                  className="pointer-events-auto rounded p-1 hover:bg-[var(--background)] hover:text-[var(--foreground)]"
                >
                  <ArrowUp className="h-3.5 w-3.5" />
                </button>
              </Tooltip>
              <Tooltip label={t("Move down")}>
                <button
                  onClick={() => onMove(block, "down")}
                  aria-label={t("Move down")}
                  className="pointer-events-auto rounded p-1 hover:bg-[var(--background)] hover:text-[var(--foreground)]"
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                </button>
              </Tooltip>
            </>
          )}
          {onChangeType && (
            <div className="relative pointer-events-auto">
              <Tooltip label={t("Change type")} suppressed={showTypeMenu}>
                <button
                  onClick={() => setShowTypeMenu((v) => !v)}
                  aria-label={t("Change type")}
                  aria-expanded={showTypeMenu}
                  className="rounded p-1 hover:bg-[var(--background)] hover:text-[var(--foreground)]"
                >
                  <Replace className="h-3.5 w-3.5" />
                </button>
              </Tooltip>
              {showTypeMenu && (
                <div data-anim="pop" className="absolute right-0 top-full mt-1 max-h-60 w-44 overflow-y-auto rounded-md border border-[var(--border)] bg-[var(--card)] p-1 shadow-lg">
                  {CHANGEABLE_TYPES.filter(
                    (type) =>
                      type !== block.type && !unavailableTypes?.includes(type),
                  ).map((type) => (
                    <button
                      key={type}
                      onClick={() => {
                        setShowTypeMenu(false);
                        onChangeType(block, type);
                      }}
                      className="block w-full rounded px-2 py-1 text-left text-xs hover:bg-[var(--background)] hover:text-[var(--foreground)]"
                    >
                      {t(type)}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {canEditBody && !editingBody && (
            <Tooltip label={t("Edit text")}>
              <button
                onClick={() => setEditingBody(true)}
                aria-label={t("Edit text")}
                className="pointer-events-auto rounded p-1 hover:bg-[var(--background)] hover:text-[var(--foreground)]"
              >
                <Pencil className="h-3.5 w-3.5" />
              </button>
            </Tooltip>
          )}
          {onRegenerate && (
            <Tooltip label={t("Regenerate")}>
              <button
                onClick={() => onRegenerate(block)}
                aria-label={t("Regenerate")}
                className="pointer-events-auto rounded p-1 hover:bg-[var(--background)] hover:text-[var(--foreground)]"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </Tooltip>
          )}
          {onDelete && (
            <Tooltip
              label={
                confirmDelete
                  ? t("Click again to delete this block")
                  : t("Delete")
              }
            >
              <button
                onClick={() => {
                  if (confirmDelete) {
                    setConfirmDelete(false);
                    onDelete(block);
                  } else {
                    setConfirmDelete(true);
                  }
                }}
                onBlur={() => setConfirmDelete(false)}
                aria-label={
                  confirmDelete
                    ? t("Click again to delete this block")
                    : t("Delete")
                }
                className={`pointer-events-auto rounded p-1 ${
                  confirmDelete
                    ? "bg-rose-500/15 text-rose-600 dark:text-rose-300"
                    : "hover:bg-rose-100 hover:text-rose-700 dark:hover:bg-rose-500/10 dark:hover:text-rose-200"
                }`}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </Tooltip>
          )}
        </div>
      )}
      <PartBoundary part={`book block ${block.type}`} content={block}>{body}</PartBoundary>
      {bookId && !originSaid && (
        <div className="mt-3 empty:hidden">
          <BlockOrigin block={block} bookId={bookId} shared={shared} />
        </div>
      )}
    </div>
  );
}
