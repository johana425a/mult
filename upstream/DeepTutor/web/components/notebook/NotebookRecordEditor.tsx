"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { submitsAnswer } from "@/lib/composer-keyboard";

const MarkdownRenderer = dynamic(
  () => import("@/components/common/MarkdownRenderer"),
  { ssr: false },
);

interface NotebookRecordEditorProps {
  title: string;
  /** Left out for a note that is only being written: its own words introduce it. */
  summary?: string;
  output: string;
  busy: boolean;
  /** Something is there that Save would keep. */
  dirty: boolean;
  titlePlaceholder?: string;
  outputPlaceholder?: string;
  /** Start in the text, not in the title. */
  startInText?: boolean;
  onTitleChange: (value: string) => void;
  onSummaryChange?: (value: string) => void;
  onOutputChange: (value: string) => void;
  onSave: () => void;
  onCancel: () => void;
}

/**
 * The record editor, for a record that is there and for a note being written.
 *
 * Fields read as one continuous document (title, then summary, then body)
 * rather than three boxed inputs, so editing feels like working on the
 * record instead of filling a form. The text takes the room of the page, and
 * the buttons stay in sight below it.
 */
export default function NotebookRecordEditor({
  title,
  summary,
  output,
  busy,
  dirty,
  titlePlaceholder,
  outputPlaceholder,
  startInText = false,
  onTitleChange,
  onSummaryChange,
  onOutputChange,
  onSave,
  onCancel,
}: NotebookRecordEditorProps) {
  const { t } = useTranslation();
  const [previewing, setPreviewing] = useState(false);
  const canSave = dirty && !busy;

  return (
    <div
      className="overflow-clip rounded-xl border border-[var(--border)] bg-[var(--card)]"
      onKeyDown={(event) => {
        if (!submitsAnswer(event)) return;
        event.preventDefault();
        if (canSave) onSave();
      }}
    >
      <div className="flex flex-col gap-1 border-b border-[var(--border)]/70 px-3 py-2.5">
        <input
          autoFocus={!startInText}
          value={title}
          onChange={(e) => onTitleChange(e.target.value)}
          placeholder={titlePlaceholder ?? t("Record title")}
          aria-label={t("Record title")}
          className="w-full border-0 bg-transparent p-0 text-[13.5px] font-semibold text-[var(--foreground)] outline-none placeholder:font-normal placeholder:text-[var(--muted-foreground)]"
        />
        {summary !== undefined && (
          <textarea
            value={summary}
            onChange={(e) => onSummaryChange?.(e.target.value)}
            placeholder={t("Short summary")}
            aria-label={t("Short summary")}
            rows={2}
            className="w-full resize-none border-0 bg-transparent p-0 text-[12.5px] leading-6 text-[var(--foreground)]/80 outline-none placeholder:text-[var(--muted-foreground)]"
          />
        )}
      </div>

      <div className="flex items-center justify-between border-b border-[var(--border)]/70 bg-[var(--muted)]/25 px-3 py-1.5">
        <span className="text-[10.5px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
          {t("Body")}
        </span>
        {/* A segmented switch rather than a toggling button: both states stay
            visible, so it never reads as "what am I looking at now?". */}
        <div
          role="tablist"
          data-slide="fill"
          aria-label={t("Body")}
          className="flex items-center gap-0.5 rounded-lg bg-[var(--muted)]/70 p-0.5 [--slide-bg:var(--background)] [--slide-shadow:var(--ds-elev-1)]"
        >
          {[
            { key: "write", label: t("Write"), active: !previewing },
            { key: "preview", label: t("Preview"), active: previewing },
          ].map((tab) => (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={tab.active}
              onClick={() => setPreviewing(tab.key === "preview")}
              className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition-[background-color,color] duration-150 ${
                tab.active
                  ? "bg-[var(--background)] text-[var(--foreground)] shadow-sm"
                  : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {previewing ? (
        <div className="min-h-[45vh] px-3 py-2.5">
          <MarkdownRenderer
            content={output || t("Nothing to preview yet.")}
            variant="prose"
            className="text-[12.5px] leading-relaxed text-[var(--foreground)]"
          />
        </div>
      ) : (
        <textarea
          autoFocus={startInText}
          value={output}
          onChange={(e) => onOutputChange(e.target.value)}
          rows={14}
          spellCheck={false}
          placeholder={outputPlaceholder}
          aria-label={t("Body")}
          className="block min-h-[45vh] w-full resize-y border-0 bg-transparent px-3 py-2.5 font-mono text-[12px] leading-relaxed text-[var(--foreground)] outline-none [field-sizing:content] placeholder:font-sans placeholder:text-[var(--muted-foreground)]"
        />
      )}

      <div className="sticky bottom-0 flex items-center justify-end gap-2 border-t border-[var(--border)]/70 bg-[var(--card)] px-3 py-2">
        {dirty && (
          <span className="mr-auto text-[11px] text-[var(--muted-foreground)]">
            {t("Unsaved changes")}
          </span>
        )}
        <button
          type="button"
          onClick={onCancel}
          disabled={busy}
          className="rounded-lg px-2.5 py-1.5 text-[12.5px] text-[var(--muted-foreground)] transition-colors duration-150 hover:text-[var(--foreground)] disabled:opacity-40"
        >
          {t("Cancel")}
        </button>
        <button
          type="button"
          onClick={onSave}
          disabled={!canSave}
          className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--primary-foreground)] transition-[opacity,transform] duration-150 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("Save")}
        </button>
      </div>
    </div>
  );
}
