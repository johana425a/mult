"use client";

import { useTranslation } from "react-i18next";
import { CheckSquare, Dumbbell, FolderMinus, Trash2, X } from "lucide-react";
import type { NotebookCategory } from "@/lib/notebook-api";
import CategoryMenu from "./CategoryMenu";
import type { BankScope } from "./useQuestionBank";
import Tooltip from "@/shared/ui/Tooltip";

interface BankSelectionBarProps {
  count: number;
  visibleCount: number;
  scope: BankScope;
  categories: NotebookCategory[];
  onSelectAll: () => void;
  onClear: () => void;
  onFile: (categoryId: number) => Promise<boolean>;
  onCreateAndFile: (name: string) => Promise<boolean>;
  onUnfileFromCurrent: () => Promise<boolean>;
  /** Practise the selected ones; left out where nothing can be practised. */
  onPractice?: () => void;
  onDelete: () => void;
}

/**
 * Floating bar for acting on a multi-selection.
 *
 * Appears only once something is selected, so the default reading view
 * stays clean; "remove from this category" is offered only while actually
 * inside a category, where it is the one unambiguous meaning.
 */
export default function BankSelectionBar({
  count,
  visibleCount,
  scope,
  categories,
  onSelectAll,
  onClear,
  onFile,
  onCreateAndFile,
  onUnfileFromCurrent,
  onPractice,
  onDelete,
}: BankSelectionBarProps) {
  const { t } = useTranslation();
  if (count === 0) return null;

  return (
    <div className="sticky bottom-4 z-20 mx-auto flex w-fit max-w-full flex-wrap items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3 py-2 shadow-lg">
      <span className="text-[12.5px] font-medium text-[var(--foreground)]">
        {count} {t("selected")}
      </span>

      {count < visibleCount && (
        <button
          type="button"
          onClick={onSelectAll}
          className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
        >
          <CheckSquare className="h-3.5 w-3.5" />
          {t("Select all")}
        </button>
      )}

      <span className="h-4 w-px bg-[var(--border)]" />

      {onPractice && (
        <button
          type="button"
          onClick={onPractice}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-2.5 py-1.5 text-[11.5px] font-medium text-[var(--primary-foreground)]"
        >
          <Dumbbell className="h-3.5 w-3.5" />
          {t("Practice")}
        </button>
      )}

      <CategoryMenu
        categories={categories}
        label={t("Add tag")}
        align="left"
        direction="up"
        variant="outlined"
        onPick={onFile}
        onCreate={onCreateAndFile}
      />

      {scope.kind === "category" && (
        <button
          type="button"
          onClick={() => void onUnfileFromCurrent()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2 py-1.5 text-[11.5px] font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
        >
          <FolderMinus className="h-3.5 w-3.5" />
          {t("Remove tag")}
        </button>
      )}

      <button
        type="button"
        onClick={onDelete}
        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2 py-1.5 text-[11.5px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--destructive)]"
      >
        <Trash2 className="h-3.5 w-3.5" />
        {t("Delete")}
      </button>

      <Tooltip label={t("Clear selection")} side="top">
        <button
          type="button"
          onClick={onClear}
          aria-label={t("Clear selection")}
          className="rounded-lg p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </Tooltip>
    </div>
  );
}
