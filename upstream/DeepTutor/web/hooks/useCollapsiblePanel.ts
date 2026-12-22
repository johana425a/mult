"use client";

import { useCallback } from "react";
import { useHydratedState } from "@/hooks/useHydratedState";
import { browserStorage } from "@/shared/storage";

function readCollapsed(storageKey: string, fallback: boolean): boolean {
  try {
    const stored = browserStorage.readRaw(
      "local",
      `panel:${storageKey}:collapsed`,
    );
    return stored == null ? fallback : stored === "1";
  } catch {
    // localStorage unavailable; keep default
    return fallback;
  }
}

/**
 * Persisted, per-key collapsed/expanded state for side panels.
 *
 * Hydration starts from `defaultCollapsed` to match the server; any later
 * mount starts from the stored choice, so navigating never replays it.
 */
export function useCollapsiblePanel(
  storageKey: string,
  defaultCollapsed = false,
) {
  const [collapsed, setCollapsedState] = useHydratedState(
    () => readCollapsed(storageKey, defaultCollapsed),
    defaultCollapsed,
  );

  const setCollapsed = useCallback(
    (value: boolean | ((prev: boolean) => boolean)) => {
      setCollapsedState((prev) => {
        const next = typeof value === "function" ? value(prev) : value;
        try {
          if (typeof window !== "undefined") {
            browserStorage.writeRaw(
              "local",
              `panel:${storageKey}:collapsed`,
              next ? "1" : "0",
            );
          }
        } catch {
          // quota / privacy mode; ignore
        }
        return next;
      });
    },
    [setCollapsedState, storageKey],
  );

  const toggle = useCallback(() => {
    setCollapsed((prev) => !prev);
  }, [setCollapsed]);

  return { collapsed, setCollapsed, toggle };
}
