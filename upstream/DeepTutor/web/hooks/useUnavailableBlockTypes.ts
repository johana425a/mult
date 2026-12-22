"use client";

import { useEffect, useState } from "react";
import { bookApi } from "@/lib/book-api";
import type { BlockType } from "@/lib/book-types";

const NONE: readonly BlockType[] = [];
let known: readonly BlockType[] | null = null;

/**
 * Block types this build cannot generate, so the reader's menus leave them out.
 *
 * DeepSteam (ADR-0034): the installed app has no Manim, and picking
 * "animation" could only end in an error. Until the server has answered nothing
 * is hidden; it swaps the type for one that works either way.
 */
export function useUnavailableBlockTypes(
  enabled: boolean,
): readonly BlockType[] {
  const [types, setTypes] = useState(known ?? NONE);

  useEffect(() => {
    if (!enabled || known) return;
    let cancelled = false;
    bookApi
      .blockTypes()
      .then(({ unavailable }) => {
        known = (unavailable ?? []) as BlockType[];
        if (!cancelled) setTypes(known);
      })
      .catch(() => {
        // The menus keep every type, as before.
      });
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  return types;
}
