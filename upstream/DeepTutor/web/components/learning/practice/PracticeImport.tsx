"use client";

import InlineMarkdown from "@/components/common/InlineMarkdown";
import { calmActionError } from "@/lib/learner-copy";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Download, FileSpreadsheet, FileUp, Loader2, X } from "lucide-react";
import {
  commitPracticeImport,
  downloadPracticeTemplate,
  previewPracticeImport,
  PracticeRequestError,
  type ImportPreview,
} from "@/lib/practice-api";
import { isKnownServiceMessage, serviceMessage } from "@/lib/service-message";
import { useCarriedState } from "@/hooks/useCarriedState";
import { useFileDrop } from "@/hooks/useFileDrop";

/** Why a file was turned down, in words that say what to change in the file. */
function importError(error: unknown): string {
  if (!(error instanceof PracticeRequestError) || error.status !== 422) {
    return calmActionError(error, "action");
  }
  // Anything else is a parser's own text about a damaged or unrelated file.
  return serviceMessage(
    isKnownServiceMessage(error.message)
      ? error.message
      : "This file could not be read. Check that it opens in a spreadsheet program, or start from the template.",
  );
}

export function PracticeImport({
  onClose,
  onImported,
  initialTarget,
  courseId = "",
  destination,
}: {
  onClose: () => void;
  onImported: (message: string) => void;
  initialTarget: "bank" | "mistakes";
  courseId?: string;
  /** Names the workspace the questions go to, where the learner can choose it. */
  destination?: ReactNode;
}) {
  const { t } = useTranslation();
  const [target, setTarget] = useCarriedState("question-import.target", () => initialTarget);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [chosen, setChosen] = useCarriedState<File | null>("question-import.file", () => null);
  const filename = chosen?.name ?? "";
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const chooser = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  async function select(file?: File) {
    if (!file || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    setPreview(null);
    setChosen(file);
    try {
      setPreview(await previewPracticeImport(file, target, courseId));
    } catch (err) {
      setError(importError(err));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  const { dragging, area } = useFileDrop(([file]) => void select(file));
  // Another workspace was chosen with a file in hand: what is new in it is
  // found out again there.
  const carried = useRef(chosen);
  useEffect(() => {
    if (carried.current) void select(carried.current);
    carried.current = null;
    // Once, when the form opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  async function commit() {
    if (!preview?.token || pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      const result = await commitPracticeImport(preview.token);
      onImported(t("Imported {{created}} questions; skipped {{duplicates}} duplicates.", result));
    } catch (err) {
      setError(calmActionError(err, "action"));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return (
    <section
      data-anim="fold"
      aria-labelledby="practice-import-title"
      className="mb-6 rounded-2xl border border-border bg-card p-5 sm:p-6"
    >
      <div className="flex items-center justify-between gap-3">
        <h2 id="practice-import-title" className="flex items-center gap-2 text-base font-semibold">
          <FileSpreadsheet size={18} />
          {t("Import questions")}
        </h2>
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          aria-label={t("Close import")}
          className="rounded-lg p-2 hover:bg-muted disabled:opacity-50"
        >
          <X size={17} />
        </button>
      </div>
      <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
        {t(
          "Import XLSX, CSV, TSV or JSON. Up to 500 questions and 5 MB per file. Every sheet of a workbook is read. Chinese and English column names are supported.",
        )}
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {destination}
        <label className="flex items-center gap-2 text-sm">
          {t("Import into")}
          <select
            value={target}
            disabled={busy}
            onChange={event => {
              setTarget(event.target.value as typeof target);
              setPreview(null);
              setChosen(null);
            }}
            className="rounded-lg border border-border bg-background p-2"
          >
            <option value="bank">{t("Question Bank")}</option>
            <option value="mistakes">{t("Mistakes")}</option>
          </select>
        </label>
        {(["xlsx", "csv"] as const).map(format => (
          <button
            key={format}
            type="button"
            onClick={() => {
              void downloadPracticeTemplate(format).catch(err => setError(calmActionError(err, "action")));
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-xs hover:bg-muted"
          >
            <Download size={14} />
            {t("Download {{format}} template", { format: format.toUpperCase() })}
          </button>
        ))}
      </div>
      <div
        {...area}
        className={`mt-4 rounded-xl border border-dashed p-5 text-center text-sm transition-colors ${
          dragging ? "border-primary bg-primary/5" : "border-border bg-muted/20"
        }`}
      >
        <input
          ref={chooser}
          type="file"
          accept=".xlsx,.csv,.tsv,.json"
          aria-label={t("Choose a question file")}
          disabled={busy}
          onChange={event => {
            void select(event.target.files?.[0]);
            event.target.value = "";
          }}
          className="hidden"
        />
        <button
          type="button"
          disabled={busy}
          onClick={() => chooser.current?.click()}
          className="mx-auto flex flex-col items-center gap-2 rounded-lg px-3 py-1 font-medium disabled:opacity-50"
        >
          <FileUp size={18} className="text-primary" />
          {t("Drop a question file here, or click to choose one")}
        </button>
        <p className="mt-2 text-xs text-muted-foreground">
          {t(
            "Question and answer are required. Use tags to organize imported questions. Review the preview before saving.",
          )}
        </p>
      </div>
      {busy && (
        <p role="status" className="mt-3 flex items-center gap-2 text-sm">
          <Loader2 size={16} className="animate-spin" />
          {t("Processing…")}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
      {preview && (
        <div className="mt-4 space-y-3">
          <p className="break-all text-sm font-medium">
            {filename} ·{" "}
            {t("{{valid}} of {{total}} rows are valid", {
              valid: preview.valid,
              total: preview.total,
            })}
          </p>
          {preview.errors.length > 0 && (
            <div
              role={preview.token ? "status" : "alert"}
              className={`max-h-40 overflow-auto rounded-lg p-3 text-sm ${
                preview.token ? "bg-muted" : "bg-destructive/5 text-destructive"
              }`}
            >
              <p className="mb-2 font-medium">
                {preview.token
                  ? t(
                      "These rows are left out. Import the others now, or correct the file and choose it again.",
                    )
                  : t("Nothing has been imported. Fix these rows and select the file again.")}
              </p>
              {preview.errors.map(error => (
                <p key={`${error.sheet}:${error.row}`}>
                  {error.sheet
                    ? t("{{sheet}}, row {{row}}", { sheet: error.sheet, row: error.row })
                    : t("Row {{row}}", { row: error.row })}
                  : {serviceMessage(error.message)}
                </p>
              ))}
            </div>
          )}
          <ol className="divide-y divide-border rounded-lg border border-border px-3">
            {preview.samples.map((question, index) => (
              <li key={index} className="py-3 text-sm">
                <p className="line-clamp-2"><InlineMarkdown content={question.question} /></p>
                <p className="mt-1 truncate text-xs text-muted-foreground">
                  {t("Correct answer")}:{" "}
                  {question.question_type === "true_false" ? (
                    t(question.correct_answer === "T" ? "True" : "False")
                  ) : (
                    <InlineMarkdown content={question.correct_answer} />
                  )}
                  {question.tags.length ? ` · ${question.tags.join(" / ")}` : ""}
                </p>
              </li>
            ))}
          </ol>
          <p className="text-xs text-muted-foreground">
            {t(
              "Existing questions are kept. Identical imports are skipped and their tags are combined.",
            )}
          </p>
          <button
            type="button"
            disabled={busy || !preview.token}
            onClick={() => void commit()}
            className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-40"
          >
            {preview.errors.length > 0 && preview.token
              ? t("Import the {{count}} valid questions", { count: preview.valid })
              : t("Confirm import")}
          </button>
        </div>
      )}
    </section>
  );
}
