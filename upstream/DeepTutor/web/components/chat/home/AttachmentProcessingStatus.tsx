"use client";

import {
  CheckCircle2,
  FileText,
  LoaderCircle,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  needsAttention,
  type AttachmentProcessingItem,
  type AttachmentProcessingPhase,
} from "@/features/chat/selectors/attachment-processing";
import { materialNote } from "@/lib/materials";
import { isKnownServiceMessage, serviceMessage } from "@/lib/service-message";
import { answerNow } from "@/lib/session-api";

type Translate = (key: string, values?: Record<string, unknown>) => string;

/** What there is to say about a file that this computer reads itself. */
function readingNote({ phase, progress }: AttachmentProcessingItem, t: Translate): string {
  if (!progress || phase === "fallback") return "";
  // The pages that the question names are there; nobody waits for the others.
  if (phase === "completed" && progress.state === "reading") return "";
  if (phase !== "partial") return materialNote(progress, t)?.text ?? "";
  const { units_read: read, unit_count: count } = progress;
  return read
    ? t("The first {{read}} of {{count}} pages were used. The rest is read for your next questions.", {
        read,
        count,
      })
    : t("It was not read in time. Your next questions can use it.");
}

function phaseLabel(phase: AttachmentProcessingPhase, t: Translate): string {
  switch (phase) {
    case "uploading":
      return t("Sending to DeepTutor");
    case "received":
      return t("Uploaded to DeepTutor");
    case "submitting":
      return t("Sending to document parser");
    case "parsing":
      return t("Document parser is processing");
    case "retrieving":
      return t("Retrieving parsed result");
    case "completed":
      return t("Ready for this answer");
    case "fallback":
      return t("Using local PDF text");
    case "partial":
      return t("Only partly read");
    case "failed":
      return t("Could not be read");
  }
}

function PhaseIcon(item: AttachmentProcessingItem) {
  const { phase, progress } = item;
  if (needsAttention(item) || progress?.empty) {
    return <TriangleAlert className="h-3.5 w-3.5 text-amber-600" />;
  }
  if (phase === "completed" || progress?.state === "ready") {
    return <CheckCircle2 className="h-3.5 w-3.5 text-green-600" />;
  }
  return (
    <LoaderCircle className="h-3.5 w-3.5 animate-spin text-[var(--primary)]" />
  );
}

/** Ends the wait for a long scan. The rest of it is read behind the conversation. */
function GoOnButton({ sessionId }: { sessionId: string }) {
  const { t } = useTranslation();
  const [asked, setAsked] = useState(false);
  return (
    <button
      type="button"
      disabled={asked}
      onClick={() => {
        setAsked(true);
        answerNow(sessionId).catch(() => setAsked(false));
      }}
      className="shrink-0 rounded-md border border-[var(--border)] px-2 py-0.5 text-[var(--foreground)] transition-colors hover:bg-[var(--muted)] disabled:opacity-60"
    >
      {t("Go on with what has been read")}
    </button>
  );
}

export default function AttachmentProcessingStatus({
  items,
}: {
  items: AttachmentProcessingItem[];
}) {
  const { t } = useTranslation();
  if (!items.length) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={t("Attachment processing")}
      className="mx-3 mb-2 space-y-1 rounded-xl border border-[var(--border)]/70 bg-[var(--muted)]/30 px-3 py-2"
    >
      {items.map((item) => {
        const note = readingNote(item, t);
        const detail = !note && needsAttention(item) ? item.detail : "";
        // A known sentence says what to do, so it is shown at once. The words
        // of a program stay one click away.
        const known = isKnownServiceMessage(detail);
        const { phase, progress, sessionId } = item;
        const waits = phase === "parsing" && progress?.state === "reading" && progress.units_read > 0;
        return (
          <div key={item.attachmentId} className="text-[11px]">
            <div className="flex min-w-0 items-center gap-2">
              <span className="shrink-0" aria-hidden="true">
                <PhaseIcon {...item} />
              </span>
              <FileText
                className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)]"
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1 truncate font-medium text-[var(--foreground)]">
                {item.filename}
              </span>
              <span className="text-[var(--muted-foreground)]">
                {note || phaseLabel(progress?.state === "ready" ? "completed" : phase, t)}
              </span>
              {waits && sessionId ? <GoOnButton sessionId={sessionId} /> : null}
            </div>
            {detail && known ? (
              <p className="ml-9 mt-0.5 break-words text-[var(--muted-foreground)]">
                {serviceMessage(detail)}
              </p>
            ) : null}
            {detail && !known ? (
              <details className="ml-9 mt-1 text-[var(--muted-foreground)]">
                <summary className="cursor-pointer select-none">
                  {t("Failure details")}
                </summary>
                <p className="mt-1 break-words">{detail}</p>
              </details>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
