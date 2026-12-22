"use client";

import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "./styles";

/**
 * A section that unfolds and folds when `open` changes.
 *
 * It only moves for a change it saw: mounting with `open` already true draws
 * the finished state, so navigation that remounts the section never replays
 * the unfold. Folded content is unmounted once the fold has finished.
 */
export function Disclosure({
  open,
  className,
  children,
}: {
  open: boolean;
  className?: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [previousOpen, setPreviousOpen] = useState(open);
  const [motion, setMotion] = useState<"open" | "close" | null>(null);

  if (previousOpen !== open) {
    setPreviousOpen(open);
    setMotion(open ? "open" : "close");
  }

  // Without a running animation there is no end event to wait for.
  useLayoutEffect(() => {
    if (!motion || !ref.current) return;
    const { animationName } = getComputedStyle(ref.current);
    // Reading the applied style is only possible after the DOM is updated.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!animationName || animationName === "none") setMotion(null);
  }, [motion]);

  if (!open && motion !== "close") return null;

  return (
    <div
      ref={ref}
      className="ds-disclosure"
      data-motion={motion ?? undefined}
      inert={!open}
      onAnimationEnd={(event) => {
        if (event.target === event.currentTarget) setMotion(null);
      }}
    >
      <div className={cn("min-h-0 min-w-0", className)}>{children}</div>
    </div>
  );
}
