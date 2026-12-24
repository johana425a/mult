import { useCallback, useEffect, useRef, useState } from "react";

import type { DraftChoices } from "@/lib/workspace-drafts";

/** A value of the message box, and how to put it back. */
type Choice<T> = [value: T, put: (value: T) => void];
// Each name has its own type.
type Choices = Record<string, Choice<any>>;

const isNothing = (value: unknown): boolean =>
  !value || (typeof value === "object" && Object.values(value).every(isNothing));

/** A part without any choice is left out, so that it never replaces a stored one. */
function chosen(part: keyof DraftChoices, from: Choices | null): DraftChoices {
  const entries = Object.entries(from ?? {}).filter(([, [value]]) => !isNothing(value));
  return entries.length
    ? { [part]: Object.fromEntries(entries.map(([name, [value]]) => [name, value])) }
    : {};
}

function same(a: Record<string, unknown> = {}, b: Record<string, unknown> = {}): boolean {
  const names = Object.keys(a);
  return names.length === Object.keys(b).length && names.every((name) => a[name] === b[name]);
}

/**
 * What a learner chose for a message that is not sent yet, for
 * `useComposerDraft` to keep with its text. The text alone would come back to
 * the default model and without its material.
 *
 * `material` belongs to the message in every conversation. `setup` is null for
 * a conversation that has started, because that one keeps its own settings.
 */
export function useDraftChoices(
  material: Choices,
  setup: Choices | null,
): { draftChoices: DraftChoices; restoreDraftChoices: (stored: DraftChoices) => void } {
  const next = { ...chosen("material", material), ...chosen("setup", setup) };
  // The same object until a choice changes: the composer compares it.
  const [draftChoices, setDraftChoices] = useState(next);
  if (!same(draftChoices.material, next.material) || !same(draftChoices.setup, next.setup)) {
    setDraftChoices(next);
  }

  const boxRef = useRef({ material, setup });
  useEffect(() => {
    boxRef.current = { material, setup };
  });
  const restoreDraftChoices = useCallback((stored: DraftChoices) => {
    for (const part of ["material", "setup"] as const) {
      for (const [name, value] of Object.entries(stored[part] ?? {})) {
        const choice = boxRef.current[part]?.[name];
        // What was chosen since, or asked for by the address, is newer.
        if (choice && isNothing(choice[0])) choice[1](value);
      }
    }
  }, []);
  return { draftChoices, restoreDraftChoices };
}
