"use client";

import { useEffect } from "react";

import { isImeComposing } from "@/lib/composer-keyboard";

/**
 * Keeps the keys of an input method away from the page.
 *
 * Enter picks a word, or takes the letters as they are, in a Chinese, Japanese
 * or Korean input method, and Escape drops it. Fields that act on Enter and
 * Escape saw these too: a chat was renamed, a notebook made or an edit thrown
 * away in the middle of a word. Only the chat boxes looked for it.
 *
 * Rich editors follow a composition themselves, so only plain fields are held.
 */
export default function ImeKeyGuard() {
  useEffect(() => {
    const guard = (event: KeyboardEvent) => {
      const field = event.target;
      if (
        (field instanceof HTMLInputElement ||
          field instanceof HTMLTextAreaElement) &&
        isImeComposing(event)
      )
        event.stopPropagation();
    };
    window.addEventListener("keydown", guard, true);
    return () => window.removeEventListener("keydown", guard, true);
  }, []);
  return null;
}
