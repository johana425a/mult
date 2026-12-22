"use client";

import { Pencil } from "lucide-react";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

const WIDTH = 124;
const HEIGHT = 34;

/** What is selected in *container*, unless it is text being typed there. */
function selectedRange(container: HTMLElement): Range | null {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  const node = range.commonAncestorContainer;
  const element = node instanceof Element ? node : node.parentElement;
  return container.contains(node) &&
    !element?.closest("input, textarea, [contenteditable=true]") &&
    range.toString().trim()
    ? range
    : null;
}

/** The button beside text the reader selects in a chapter. */
export default function SelectionCapture({
  container,
  onCapture,
}: {
  container: HTMLElement | null;
  onCapture: () => void;
}) {
  const { t } = useTranslation();
  const [place, setPlace] = useState<{ left: number; top: number } | null>(
    null,
  );

  useEffect(() => {
    if (!container) return;
    const show = () => {
      const range = selectedRange(container);
      if (!range) return setPlace(null);
      const rect =
        [...range.getClientRects()].at(-1) ?? range.getBoundingClientRect();
      const below = rect.bottom + 8;
      setPlace({
        left: Math.max(
          12,
          Math.min(rect.right - WIDTH, window.innerWidth - WIDTH - 12),
        ),
        top:
          below + HEIGHT < window.innerHeight - 12
            ? below
            : Math.max(12, rect.top - HEIGHT - 8),
      });
    };
    // Shown when the selection is made, not while it is being dragged.
    const settle = () => requestAnimationFrame(show);
    const gone = () => {
      if (!selectedRange(container)) setPlace(null);
    };
    const hide = () => setPlace(null);
    document.addEventListener("mouseup", settle);
    document.addEventListener("keyup", settle);
    document.addEventListener("selectionchange", gone);
    container.addEventListener("scroll", hide, { passive: true });
    return () => {
      document.removeEventListener("mouseup", settle);
      document.removeEventListener("keyup", settle);
      document.removeEventListener("selectionchange", gone);
      container.removeEventListener("scroll", hide);
    };
  }, [container]);

  if (!place) return null;
  return createPortal(
    <button
      data-anim="pop"
      type="button"
      // Pressing it must not drop the selection it is about to save.
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => {
        onCapture();
        setPlace(null);
      }}
      style={place}
      className="fixed z-40 inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-xs font-medium text-[var(--foreground)] shadow-lg hover:border-[var(--primary)]/50 hover:text-[var(--primary)]"
    >
      <Pencil className="h-3.5 w-3.5" />
      {t("Save selection")}
    </button>,
    document.body,
  );
}
