"use client";

import { useState } from "react";
import { browserStorage } from "@/shared/storage";

const draftKey = (name: string) => `deeptutor.form-draft.${name}`;

/** Text that comes back to a form that is closed. What was typed there since then stays. */
export function keepFormDraft(name: string, text: string) {
  if (!browserStorage.readRaw("session", draftKey(name)))
    browserStorage.writeRaw("session", draftKey(name), text);
}

/**
 * The text of a form that has not been used yet. Closing the form, reloading
 * the page or choosing another workspace does not lose it; `forget` ends it.
 * A form that edits something saved starts from `saved` and keeps no draft.
 * Without either it starts from `suggestion`, which is no draft until the
 * learner changes it.
 */
export function useFormDraft(name: string, saved?: string, suggestion = "") {
  const key = draftKey(name);
  const kept = saved === undefined;
  const [text, setText] = useState(
    () => saved ?? (browserStorage.readRaw("session", key) || suggestion),
  );
  const change = (next: string) => {
    setText(next);
    if (kept) browserStorage.writeRaw("session", key, next);
  };
  const forget = () => {
    if (kept) browserStorage.removeRaw("session", key);
  };
  return [text, change, forget] as const;
}
