"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  attachmentRejectionText,
  fileToPendingAttachment,
  readAttachmentFiles,
  selectAttachmentFiles,
  type AttachmentRejection,
  type FileAttachment,
} from "@/features/chat/controllers/pending-attachments";
import type { AttachmentLimits } from "@/lib/attachment-limits";

const ERROR_SHOWN_MS = 8000;

/**
 * Takes files into a question box and says which ones it could not take.
 *
 * `readingFiles` is true while a file is being read. A question sent in that
 * time would go without the file, so the box must wait for it.
 */
export function useAttachmentFiles({
  attachedBytes,
  limits,
  onRead,
}: {
  /** The size of what the box already holds. */
  attachedBytes: number;
  limits: AttachmentLimits;
  onRead: (attachments: FileAttachment[]) => void;
}) {
  const { t } = useTranslation();
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const [batchesBeingRead, setBatchesBeingRead] = useState(0);
  const errorTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (errorTimer.current) clearTimeout(errorTimer.current);
    },
    [],
  );

  const report = useCallback(
    (rejected: AttachmentRejection[]) => {
      if (!rejected.length) return;
      setAttachmentError(attachmentRejectionText(rejected, t));
      if (errorTimer.current) clearTimeout(errorTimer.current);
      errorTimer.current = setTimeout(() => {
        setAttachmentError(null);
        errorTimer.current = null;
      }, ERROR_SHOWN_MS);
    },
    [t],
  );

  /** The number of files it takes, known before they have been read. */
  const addFiles = useCallback(
    (files: File[]): number => {
      const { accepted, rejected } = selectAttachmentFiles(
        files,
        attachedBytes,
        limits,
      );
      report(rejected);
      if (!accepted.length) return 0;
      setBatchesBeingRead((count) => count + 1);
      void readAttachmentFiles(accepted, fileToPendingAttachment).then(
        ({ attachments, rejected: unreadable }) => {
          setBatchesBeingRead((count) => count - 1);
          if (attachments.length) onRead(attachments);
          if (unreadable.length) report([...rejected, ...unreadable]);
        },
      );
      return accepted.length;
    },
    [attachedBytes, limits, onRead, report],
  );

  return { addFiles, attachmentError, readingFiles: batchesBeingRead > 0 };
}
