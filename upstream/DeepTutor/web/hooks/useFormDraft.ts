"use client";

import { useState } from "react";
import { browserStorage } from "@/shared/storage";

/**
 * The text of a form that has not been used yet. Closing the form, reloading
 * the page or choosing another workspace does not lose it; `forget` ends it.
 * A form that edits something saved starts from `saved` and keeps no draft.
 */
export function useFormDraft(name: string, saved?: string) {
  const key = `deeptutor.form-draft.${name}`;
  const kept = saved === undefined;
  const [text, setText] = useState(
    () => saved ?? browserStorage.readRaw("session", key) ?? "",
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
