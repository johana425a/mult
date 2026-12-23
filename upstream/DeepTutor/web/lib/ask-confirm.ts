/**
 * Asks the learner before something is deleted, in a window of the app
 * (ADR 0067).
 *
 * `window.confirm` shows a window of the system: it speaks the language of the
 * system, stops everything else on the page, and on Windows can leave the text
 * fields of an Electron window without focus.
 */

export interface ConfirmQuestion {
  /** Heading: the question itself, up to its question mark. */
  title: string;
  /** What follows the question in the same message. */
  detail: string;
  /** Label of the button that says yes. The host has a default. */
  action?: string;
}

type Ask = (question: ConfirmQuestion) => Promise<boolean>;
let host: Ask | null = null;

/** The one window that shows the questions. */
export function hostConfirm(ask: Ask): () => void {
  host = ask;
  return () => {
    if (host === ask) host = null;
  };
}

export function splitQuestion(message: string): Pick<ConfirmQuestion, "title" | "detail"> {
  const end = message.search(/[?？]/) + 1;
  return end
    ? { title: message.slice(0, end), detail: message.slice(end).trim() }
    : { title: message, detail: "" };
}

/** Resolves to true only for a clear yes. */
export async function askConfirm(message: string, action?: string): Promise<boolean> {
  // Without its host the question must still be asked.
  if (!host) return window.confirm(message);
  return host({ ...splitQuestion(message), action });
}
