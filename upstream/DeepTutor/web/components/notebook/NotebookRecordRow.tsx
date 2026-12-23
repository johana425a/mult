"use client";

import { calmActionError } from "@/lib/learner-copy";
import Tooltip from "@/shared/ui/Tooltip";
import dynamic from "next/dynamic";
import { useEffect, useRef, useState } from "react";
import {
  BookOpen,
  Bot,
  ChevronRight,
  ExternalLink,
  Lightbulb,
  ListChecks,
  MessageSquare,
  NotebookPen,
  Pencil,
  Search,
  Video,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import NotebookRecordActions from "@/components/notebook/NotebookRecordActions";
import NotebookRecordEditor from "@/components/notebook/NotebookRecordEditor";
import { plainTextPreview } from "@/lib/chat-outline";
import { withFormulasAsText } from "@/lib/formula-text";
import { notify } from "@/lib/notifications";
import type { NotebookRecordItem, NotebookSummary } from "@/lib/notebook-api";
import { recordTypeLabel } from "@/lib/notebook-selection-types";
import { interfaceLocale } from "@/lib/datetime";
import { withLocalRoles } from "@/lib/transcript-roles";

const MarkdownRenderer = dynamic(
  () => import("@/components/common/MarkdownRenderer"),
  { ssr: false },
);

interface NotebookRecordRowProps {
  record: NotebookRecordItem;
  notebooks: NotebookSummary[];
  currentNotebookId: string;
  expanded: boolean;
  onToggle: () => void;
  onEdit: (
    recordId: string,
    changes: { title?: string; summary?: string; output?: string },
  ) => Promise<void>;
  onDelete: (recordId: string) => Promise<void>;
  onRelocate: (
    recordId: string,
    targetNotebookId: string,
    mode: "move" | "copy",
  ) => Promise<void>;
  onOpenSession: (sessionId: string) => void;
  /** Bring this record into view: the learner has just saved it or asked for it. */
  bringIntoView?: boolean;
}

const BADGES: Record<
  string,
  { className: string; icon: typeof MessageSquare }
> = {
  chat: {
    className: "bg-sky-100 text-sky-700 dark:bg-sky-900/40 dark:text-sky-300",
    icon: MessageSquare,
  },
  tutorbot: {
    className:
      "bg-violet-100 text-violet-700 dark:bg-violet-900/40 dark:text-violet-300",
    icon: Bot,
  },
  research: {
    className:
      "bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300",
    icon: Search,
  },
  co_writer: {
    className:
      "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300",
    icon: Pencil,
  },
  solve: {
    className:
      "bg-indigo-100 text-indigo-700 dark:bg-indigo-900/40 dark:text-indigo-300",
    icon: Lightbulb,
  },
  question: {
    className:
      "bg-rose-100 text-rose-700 dark:bg-rose-900/40 dark:text-rose-300",
    icon: ListChecks,
  },
  reading: {
    className:
      "bg-teal-100 text-teal-700 dark:bg-teal-900/40 dark:text-teal-300",
    icon: BookOpen,
  },
  video_learning: {
    className: "bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300",
    icon: Video,
  },
  note: {
    className:
      "bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300",
    icon: NotebookPen,
  },
};

const FALLBACK_BADGE = {
  className:
    "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400",
  icon: NotebookPen,
};

/** Whether the summary only says how the text below it begins. */
function repeatsTheText(summary: string, output: string): boolean {
  const begins = plainTextPreview(summary, 80).replace(/…$/, "");
  return plainTextPreview(output, 2_000).startsWith(begins);
}

/** Which confirmation the dialog is currently asking for, if any. */
type Pending = null | "delete" | "discard";

export default function NotebookRecordRow({
  record,
  notebooks,
  currentNotebookId,
  expanded,
  onToggle,
  onEdit,
  onDelete,
  onRelocate,
  onOpenSession,
  bringIntoView = false,
}: NotebookRecordRowProps) {
  const { t } = useTranslation();
  const rowRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (bringIntoView) rowRef.current?.scrollIntoView({ block: "start" });
  }, [bringIntoView]);
  const headerRef = useRef<HTMLDivElement>(null);
  const toggle = () => {
    onToggle();
    // Closing a long record above takes away the page under the reader's eyes.
    requestAnimationFrame(() =>
      headerRef.current?.scrollIntoView?.({ block: "nearest" }),
    );
  };
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending>(null);
  const [draftTitle, setDraftTitle] = useState(record.title);
  const [draftSummary, setDraftSummary] = useState(record.summary ?? "");
  const [draftOutput, setDraftOutput] = useState(record.output ?? "");
  const [failure, setFailure] = useState<string | null>(null);

  // Re-seed the draft whenever a different record lands in this row, or the
  // saved values change underneath an idle editor.
  useEffect(() => {
    if (editing) return;
    setDraftTitle(record.title);
    setDraftSummary(record.summary ?? "");
    setDraftOutput(record.output ?? "");
  }, [record.id, record.title, record.summary, record.output, editing]);

  const badge = BADGES[record.type] ?? null;
  const BadgeIcon = badge?.icon ?? FALLBACK_BADGE.icon;
  const partnerName =
    typeof record.metadata?.partner_name === "string"
      ? record.metadata.partner_name.trim()
      : "";
  const badgeLabel =
    record.type === "tutorbot" && partnerName
      ? partnerName
      : t(recordTypeLabel(record.type));

  const sessionId = String(record.metadata?.session_id ?? "");
  const canOpenSession = record.type === "chat" && Boolean(sessionId);
  const moveTargets = notebooks.filter(
    (n) => n.id !== currentNotebookId && !n.unreadable,
  );

  const dirty =
    draftTitle !== record.title ||
    draftSummary !== (record.summary ?? "") ||
    draftOutput !== (record.output ?? "");

  const startEditing = () => {
    setDraftTitle(record.title);
    setDraftSummary(record.summary ?? "");
    setDraftOutput(record.output ?? "");
    setFailure(null);
    setEditing(true);
  };

  const leaveEditor = () => {
    setEditing(false);
    setFailure(null);
    setPending(null);
  };

  const requestCancel = () => {
    if (dirty) {
      setPending("discard");
      return;
    }
    leaveEditor();
  };

  const save = async () => {
    if (!draftTitle.trim()) {
      setFailure(t("A record needs a title."));
      return;
    }
    setBusy(true);
    setFailure(null);
    try {
      // Send only what actually changed — the backend treats an omitted
      // field as "leave alone", which is how a rename keeps the record's
      // other values intact.
      const changes: { title?: string; summary?: string; output?: string } = {};
      if (draftTitle !== record.title) changes.title = draftTitle.trim();
      if (draftSummary !== (record.summary ?? ""))
        changes.summary = draftSummary;
      if (draftOutput !== (record.output ?? "")) changes.output = draftOutput;
      if (Object.keys(changes).length) await onEdit(record.id, changes);
      setEditing(false);
      notify(t("Record saved"), { tone: "success" });
    } catch (err) {
      setFailure(calmActionError(err, "action"));
    } finally {
      setBusy(false);
    }
  };

  const runDelete = async () => {
    setBusy(true);
    setPending(null);
    try {
      await onDelete(record.id);
      notify(t("Record deleted"), { tone: "success" });
    } catch (err) {
      setFailure(calmActionError(err, "action"));
      setBusy(false);
    }
  };

  const runRelocate = async (targetId: string, mode: "move" | "copy") => {
    const target = notebooks.find((n) => n.id === targetId);
    setBusy(true);
    setFailure(null);
    try {
      await onRelocate(record.id, targetId, mode);
      notify(
        mode === "move"
          ? t('Moved to "{{name}}"', { name: target?.name ?? targetId })
          : t('Copied to "{{name}}"', { name: target?.name ?? targetId }),
        { tone: "success" },
      );
    } catch (err) {
      setFailure(calmActionError(err, "action"));
    } finally {
      setBusy(false);
    }
  };

  const timestamp = record.created_at
    ? new Date(record.created_at * 1000).toLocaleString(interfaceLocale())
    : "";

  return (
    <div
      ref={rowRef}
      className={`group/row transition-opacity duration-150 ${busy ? "pointer-events-none opacity-50" : ""}`}
    >
      {/* The line of an open record stays in sight above its text. */}
      <div
        ref={headerRef}
        className={`flex items-center gap-2.5 px-3 transition-colors duration-150 ${
          expanded
            ? "sticky top-0 z-10 bg-[var(--background)] hover:bg-[color-mix(in_srgb,var(--muted)_40%,var(--background))]"
            : "hover:bg-[var(--muted)]/40"
        }`}
      >
        <button
          type="button"
          onClick={toggle}
          className="flex min-w-0 flex-1 items-center gap-2.5 py-2.5 text-left focus-visible:outline-none"
          aria-expanded={expanded}
        >
          <ChevronRight
            size={13}
            className={`shrink-0 text-[var(--muted-foreground)] transition-transform duration-200 ${expanded ? "rotate-90" : ""}`}
          />
          <span
            className={`inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-medium ${badge?.className ?? FALLBACK_BADGE.className}`}
          >
            <BadgeIcon size={10} />
            {badgeLabel}
          </span>
          <span className="min-w-0 flex-1 truncate text-[13px] font-medium text-[var(--foreground)]">
            {record.title}
          </span>
        </button>

        {/* The timestamp holds its place whether or not the row is hovered —
            swapping it out for the action button made rows twitch. */}
        <span className="shrink-0 text-[11px] tabular-nums text-[var(--muted-foreground)]">
          {timestamp}
        </span>

          <Tooltip label={t("Edit record")} side="top">
            <button
              type="button"
              disabled={busy}
              aria-label={t("Edit record")}
              onClick={() => {
                if (!expanded) onToggle();
                startEditing();
              }}
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[var(--muted-foreground)] opacity-60 transition-[background-color,color,opacity,transform] duration-150 active:scale-[0.97] hover:bg-[var(--muted)] hover:text-[var(--foreground)] hover:opacity-100 focus-visible:bg-[var(--muted)] focus-visible:text-[var(--foreground)] focus-visible:opacity-100 focus-visible:outline-none disabled:opacity-30"
            >
              <Pencil size={14} />
            </button>
          </Tooltip>

        <NotebookRecordActions
          targets={moveTargets}
          disabled={busy}
          onEdit={() => {
            if (!expanded) onToggle();
            startEditing();
          }}
          onDelete={() => setPending("delete")}
          onRelocate={(targetId, mode) => void runRelocate(targetId, mode)}
        />
      </div>

      {expanded && (
        <div data-anim="fold" className="px-3 pb-4 pl-9">
          {failure && (
            <p
              role="alert"
              className="mb-2.5 rounded-lg bg-[var(--destructive)]/10 px-3 py-2 text-[12px] text-[var(--destructive)]"
            >
              {failure}
            </p>
          )}

          {editing ? (
            <NotebookRecordEditor
              title={draftTitle}
              summary={draftSummary}
              output={draftOutput}
              busy={busy}
              dirty={dirty}
              onTitleChange={setDraftTitle}
              onSummaryChange={setDraftSummary}
              onOutputChange={setDraftOutput}
              onSave={() => void save()}
              onCancel={requestCancel}
            />
          ) : (
            <>
              {record.summary && !repeatsTheText(record.summary, record.output) && (
                <p className="mb-2.5 text-[12.5px] leading-6 text-[var(--foreground)]/80">
                  {withFormulasAsText(record.summary)}
                </p>
              )}
              {record.type !== "chat" && record.user_query && (
                <p className="mb-2.5 text-[12px] text-[var(--muted-foreground)]">
                  <span className="font-medium">{t("Query:", { nsSeparator: false })}</span>{" "}
                  {record.user_query}
                </p>
              )}
              {canOpenSession && (
                <button
                  type="button"
                  onClick={() => onOpenSession(sessionId)}
                  className="mb-2.5 inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-[11.5px] font-medium text-[var(--foreground)] transition-[background-color,border-color,color,transform] duration-150 active:scale-[0.98] hover:border-[var(--primary)]/40 hover:text-[var(--primary)]"
                >
                  <ExternalLink size={12} />
                  {t("Open chat session")}
                </button>
              )}
              <div className="rounded-lg border border-[var(--border)] bg-[var(--muted)]/25 px-3 py-2.5">
                <MarkdownRenderer
                  content={withLocalRoles(record.output || "", t)}
                  variant="prose"
                  className="text-[12.5px] leading-relaxed text-[var(--foreground)]"
                />
              </div>
            </>
          )}
        </div>
      )}

      <ConfirmDialog
        open={pending === "delete"}
        title={t("Delete this record?")}
        confirmLabel={t("Delete")}
        tone="danger"
        busy={busy}
        onConfirm={() => void runDelete()}
        onCancel={() => setPending(null)}
      >
        <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t('"{{title}}" will be removed from this notebook.', {
            title: record.title,
          })}
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={pending === "discard"}
        title={t("Discard your changes?")}
        confirmLabel={t("Discard")}
        tone="danger"
        onConfirm={leaveEditor}
        onCancel={() => setPending(null)}
      >
        <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          {t("Your edits to this record have not been saved yet.")}
        </p>
      </ConfirmDialog>
    </div>
  );
}
