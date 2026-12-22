"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import NotebookRecordEditor from "@/components/notebook/NotebookRecordEditor";
import { useFormDraft } from "@/hooks/useFormDraft";
import { askConfirm } from "@/lib/ask-confirm";
import { plainTextPreview } from "@/lib/chat-outline";
import { calmActionError } from "@/lib/learner-copy";

/** A note without a title is called by its first line. */
function titleOf(title: string, text: string): string {
  const given = title.replace(/\s+/g, " ").trim();
  if (given) return given;
  const lines = text.split("\n").map((line) => plainTextPreview(line, 40));
  return lines.find(Boolean) ?? "";
}

interface NotebookNoteFormProps {
  notebookId: string;
  onSave: (note: { title: string; text: string }) => Promise<void>;
  onClose: () => void;
}

/**
 * A note the learner writes in the notebook itself. What is typed stays in the
 * browser until it is saved or thrown away, so opening something else in
 * between loses nothing.
 */
export default function NotebookNoteForm({
  notebookId,
  onSave,
  onClose,
}: NotebookNoteFormProps) {
  const { t } = useTranslation();
  const [title, setTitle, forgetTitle] = useFormDraft(`note-title.${notebookId}`);
  const [text, setText, forgetText] = useFormDraft(`note-text.${notebookId}`);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const written = Boolean(text.trim());

  const close = () => {
    forgetTitle();
    forgetText();
    onClose();
  };

  const cancel = async () => {
    if (
      (written || title.trim()) &&
      !(await askConfirm(
        t("Discard this note? What you wrote has not been saved yet."),
        t("Discard"),
      ))
    )
      return;
    close();
  };

  const save = async () => {
    setBusy(true);
    setFailure(null);
    try {
      await onSave({ title: titleOf(title, text) || t("Note"), text: text.trim() });
      close();
    } catch (err) {
      setFailure(calmActionError(err, "save"));
      setBusy(false);
    }
  };

  return (
    <div data-anim="fold" className="border-b border-[var(--border)]/70 p-3">
      {failure && (
        <p
          role="alert"
          className="mb-2.5 rounded-lg bg-[var(--destructive)]/10 px-3 py-2 text-[12px] text-[var(--destructive)]"
        >
          {failure}
        </p>
      )}
      <NotebookRecordEditor
        startInText
        title={title}
        output={text}
        busy={busy}
        dirty={written}
        titlePlaceholder={t("Title (optional, otherwise the first line)")}
        outputPlaceholder={t(
          "Write what you want to keep. Markdown and formulas are shown in the preview.",
        )}
        onTitleChange={setTitle}
        onOutputChange={setText}
        onSave={() => void save()}
        onCancel={() => void cancel()}
      />
    </div>
  );
}
