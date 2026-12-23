"use client";

import { useCallback, useEffect, useLayoutEffect, useState, type RefObject } from "react";

/**
 * Whether any part of the element that `find` returns is inside the scrolling
 * area. Looked up each time: a card can be drawn again under the same id.
 */
export function useOnScreen(
  rootRef: RefObject<HTMLElement | null>,
  find: () => Element | null,
): boolean {
  const [onScreen, setOnScreen] = useState(false);
  const measure = useCallback(() => {
    const view = rootRef.current?.getBoundingClientRect();
    const element = view && find()?.getBoundingClientRect();
    setOnScreen(Boolean(element && element.bottom > view.top && element.top < view.bottom));
  }, [find, rootRef]);

  // Every render can move the element: a reply grows above or below it.
  // eslint-disable-next-line react-hooks/set-state-in-effect -- where the element lies is known only after layout; an unchanged answer renders nothing.
  useLayoutEffect(measure);
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    root.addEventListener("scroll", measure, { passive: true });
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => {
      root.removeEventListener("scroll", measure);
      observer.disconnect();
    };
  });
  return onScreen;
}
