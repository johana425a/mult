"use client";

import { useLayoutEffect, useRef, type RefObject } from "react";

/**
 * Fades a container in when the view it shows changes (ADR 0033).
 *
 * For containers that stay mounted while their content is swapped. The first
 * view draws at rest. Opacity only: a transform would make the container the
 * reference box of any fixed dialog inside it.
 */
export function useViewFade(ref: RefObject<HTMLElement | null>, view: string): void {
  const shown = useRef(view);
  useLayoutEffect(() => {
    if (shown.current === view) return;
    shown.current = view;
    const element = ref.current;
    if (!element?.animate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    element.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 220, easing: "ease-out" });
  }, [ref, view]);
}
