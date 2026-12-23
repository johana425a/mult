import type { AttachmentLimits } from "@/lib/attachment-limits";
import {
  classifyFile,
  isSvgFilename,
  unsupportedFileText,
} from "@/lib/doc-attachments";
import {
  extractBase64FromDataUrl,
  readFileAsDataUrl,
} from "@/lib/file-attachments";

export interface PendingAttachment {
  type: string;
  filename: string;
  base64?: string;
  previewUrl?: string;
  size?: number;
  mimeType?: string;
}

/** An attachment made from a file that this page has read. */
export interface FileAttachment extends PendingAttachment {
  type: "image" | "file";
  base64: string;
  size: number;
}

export type AttachmentRejectionReason =
  | "unsupported"
  | "too_large"
  | "quota"
  | "unreadable";

export interface AttachmentRejection {
  name: string;
  type: string;
  reason: AttachmentRejectionReason;
}

const REJECTION_TEXTS = {
  too_large: "File too large: {{name}}",
  quota: "Too many files, skipped some",
  unreadable:
    "{{name}} could not be read, so it was not attached. It may have been moved, be locked by another program, or exist only in the cloud.",
} as const;

/** A sentence names this many files; more would push the input box away. */
const NAMED_FILES = 3;

/** What the learner reads about the files that a composer did not take. */
export function attachmentRejectionText(
  rejected: AttachmentRejection[],
  t: (key: string, values?: Record<string, string>) => string,
): string {
  const namesByText = new Map<string, string[]>();
  for (const { name, type, reason } of rejected) {
    const text =
      reason === "unsupported"
        ? unsupportedFileText({ name, type })
        : REJECTION_TEXTS[reason];
    namesByText.set(text, [...(namesByText.get(text) ?? []), name]);
  }
  return Array.from(namesByText, ([text, names]) => {
    const named = names.slice(0, NAMED_FILES).join(t("source list separator"));
    return t(text, { name: names.length > NAMED_FILES ? `${named}…` : named });
  }).join(" ");
}

export function selectAttachmentFiles(
  files: File[],
  existingBytes: number,
  limits: AttachmentLimits,
): { accepted: File[]; rejected: AttachmentRejection[] } {
  let runningTotal = existingBytes;
  const accepted: File[] = [];
  const rejected: AttachmentRejection[] = [];
  const reject = (file: File, reason: AttachmentRejectionReason) =>
    rejected.push({ name: file.name, type: file.type, reason });

  for (const file of files) {
    if (!classifyFile(file)) {
      reject(file, "unsupported");
      continue;
    }
    if (file.size > limits.maxFileBytes) {
      reject(file, "too_large");
      continue;
    }
    if (runningTotal + file.size > limits.maxTotalBytes) {
      reject(file, "quota");
      break;
    }
    runningTotal += file.size;
    accepted.push(file);
  }

  return { accepted, rejected };
}

export async function fileToPendingAttachment(
  file: File,
): Promise<FileAttachment> {
  const raw = await readFileAsDataUrl(file);
  const svg = isSvgFilename(file.name) || file.type === "image/svg+xml";
  const isImage = !svg && file.type.startsWith("image/");
  return {
    type: isImage ? "image" : "file",
    filename: file.name,
    base64: extractBase64FromDataUrl(raw),
    previewUrl: isImage || svg ? raw : undefined,
    size: file.size,
    mimeType: file.type || undefined,
  };
}

/**
 * Read the files a learner chose.
 *
 * A file can be gone, locked, or still in the cloud when it is read. It is
 * named in `rejected`, and the others are attached all the same.
 */
export async function readAttachmentFiles<T>(
  files: File[],
  read: (file: File) => Promise<T>,
): Promise<{ attachments: T[]; rejected: AttachmentRejection[] }> {
  const attachments: T[] = [];
  const rejected: AttachmentRejection[] = [];
  const results = await Promise.allSettled(files.map(read));
  results.forEach((result, index) => {
    if (result.status === "fulfilled") {
      attachments.push(result.value);
      return;
    }
    const { name, type } = files[index];
    rejected.push({ name, type, reason: "unreadable" });
  });
  return { attachments, rejected };
}

/**
 * The most text the input box takes. A whole chapter in the box would reflow
 * on every keystroke, so a longer paste becomes a file instead.
 */
export const COMPOSER_MAX_CHARS = 32_000;

/**
 * The pasted text as a file, when the input box could not hold all of it.
 *
 * The browser cuts a paste at `maxLength` without a word, so a learner who
 * pasted a chapter would get an answer about its first half only.
 */
export function overlongPasteAsFile(
  field: Pick<HTMLTextAreaElement, "value" | "selectionStart" | "selectionEnd">,
  pasted: string,
  name: string,
  takenNames: readonly string[] = [],
): File | null {
  const selected = Math.abs(field.selectionEnd - field.selectionStart);
  if (field.value.length - selected + pasted.length <= COMPOSER_MAX_CHARS) {
    return null;
  }
  let filename = `${name}.txt`;
  for (let copy = 2; takenNames.includes(filename); copy += 1) {
    filename = `${name} ${copy}.txt`;
  }
  return new File([pasted], filename, { type: "text/plain" });
}
