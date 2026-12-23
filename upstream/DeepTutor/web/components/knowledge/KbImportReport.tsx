"use client";

import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { KnowledgeImportReport } from "@/features/knowledge/model/types";
import { rejectedReason } from "@/lib/knowledge-helpers";

const SHOWN = 20;

/** Whether an upload did anything that the learner would not expect. */
export function worthTelling(
  report: KnowledgeImportReport | undefined,
): report is KnowledgeImportReport {
  return Boolean(
    report &&
      (report.duplicates.length ||
        report.renamed.length ||
        report.rejected.length),
  );
}

function FileLines({ title, lines }: { title: string; lines: string[] }) {
  const { t } = useTranslation();
  return (
    <div>
      <p>{title}</p>
      <ul className="mt-0.5 list-disc pl-5 text-[var(--muted-foreground)]">
        {lines.slice(0, SHOWN).map((line, index) => (
          <li key={`${index}:${line}`} className="break-words">
            {line}
          </li>
        ))}
        {lines.length > SHOWN ? (
          <li>
            {t("and {{count}} more files", { count: lines.length - SHOWN })}
          </li>
        ) : null}
      </ul>
    </div>
  );
}

/**
 * What became of the files of an upload that are not simply in the list under
 * their own name: kept beside another file of that name, there already, or not
 * taken at all.
 */
export default function KbImportReport({
  report,
  onClose,
}: {
  report: KnowledgeImportReport;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      role="status"
      className="flex items-start justify-between gap-3 border-b border-[var(--border)] bg-[var(--card)] px-4 py-2 text-[12.5px] text-[var(--foreground)]"
    >
      <div className="max-h-48 min-w-0 flex-1 space-y-1.5 overflow-y-auto">
        {report.renamed.length > 0 ? (
          <FileLines
            title={t(
              "There was a different file with the same name. Both are kept, and the new one has a number.",
            )}
            lines={report.renamed.map((item) => item.path)}
          />
        ) : null}
        {report.rejected.length > 0 ? (
          <FileLines
            title={t("These files could not be added.")}
            lines={report.rejected.map(
              (item) =>
                `${item.file} — ${t(rejectedReason(item.file, item.reason))}`,
            )}
          />
        ) : null}
        {report.duplicates.length > 0 ? (
          <p>
            {t(
              "{{count}} files were here already with the same content, so they were not stored again.",
              { count: report.duplicates.length },
            )}
          </p>
        ) : null}
      </div>
      <button
        type="button"
        onClick={onClose}
        aria-label={t("Dismiss")}
        className="shrink-0 rounded-md p-1 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
