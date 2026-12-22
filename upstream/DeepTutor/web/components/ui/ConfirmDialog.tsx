"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  /** Body content — plain text or richer markup (e.g. an avatar row). */
  children?: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** "danger" renders a red confirm button for destructive actions. */
  tone?: "default" | "danger";
  /** Disables the buttons and swaps the confirm label while pending. */
  busy?: boolean;
  busyLabel?: string;
  onConfirm: () => void;
  onCancel: () => void;
}

/**
 * Small confirmation modal in the app's dialog style (overlay + card).
 * `askConfirm` (lib/ask-confirm.ts) opens it with one call. Closes on Escape
 * and on overlay click; the cancel button takes initial focus so a stray Enter
 * never triggers a destructive action. The keyboard stays inside while it is
 * open and returns to where it was afterwards.
 */
export function ConfirmDialog({ open, ...question }: ConfirmDialogProps) {
  return open ? <OpenConfirmDialog {...question} /> : null;
}

function OpenConfirmDialog({
  title,
  children,
  confirmLabel,
  cancelLabel,
  tone = "default",
  busy = false,
  busyLabel,
  onConfirm,
  onCancel,
}: Omit<ConfirmDialogProps, "open">) {
  const { t } = useTranslation();
  const resolvedCancelLabel = cancelLabel ?? t("Cancel");
  const card = useRef<HTMLDivElement>(null);
  const [before] = useState(() => document.activeElement as HTMLElement | null);

  useEffect(
    () => () => {
      if (before?.isConnected) before.focus();
    },
    [before],
  );

  useEffect(() => {
    // Ahead of the dialog underneath, which would close along with this one.
    const onEscape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.stopImmediatePropagation();
      if (!busy) onCancel();
    };
    window.addEventListener("keydown", onEscape, true);
    return () => window.removeEventListener("keydown", onEscape, true);
  }, [busy, onCancel]);

  const keepInside = (event: KeyboardEvent) => {
    if (event.key !== "Tab") return;
    const buttons = [...(card.current?.querySelectorAll<HTMLElement>("button:enabled, a[href]") ?? [])];
    const at = buttons.indexOf(document.activeElement as HTMLElement);
    const next = at + (event.shiftKey ? -1 : 1);
    if (at >= 0 && next >= 0 && next < buttons.length) return;
    event.preventDefault();
    buttons.at(event.shiftKey ? -1 : 0)?.focus();
  };

  return (
    <div
      data-anim="overlay"
      className="fixed inset-0 z-[120] flex items-center justify-center bg-[var(--overlay)] px-4"
      role="alertdialog"
      aria-modal="true"
      aria-label={title}
      onKeyDown={keepInside}
      onClick={() => {
        if (!busy) onCancel();
      }}
    >
      <div
        ref={card}
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-sm rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-xl"
      >
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold text-[var(--foreground)]">
            {title}
          </h2>
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            className="dt-interactive rounded-md p-1 text-[var(--muted-foreground)] hover:bg-[var(--background)] hover:text-[var(--foreground)] disabled:opacity-40"
            aria-label={t("Close")}
          >
            <X size={16} />
          </button>
        </div>

        {children && (
          <div className="mb-4 text-sm text-[var(--muted-foreground)]">
            {children}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            disabled={busy}
            autoFocus
            className="dt-interactive rounded-lg px-3 py-1.5 text-sm text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-40"
          >
            {resolvedCancelLabel}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy}
            className={`dt-interactive rounded-lg px-3 py-1.5 text-sm font-medium disabled:opacity-40 ${
              tone === "danger"
                ? "bg-red-600 text-white hover:bg-red-700"
                : "bg-[var(--foreground)] text-[var(--background)] hover:opacity-90"
            }`}
          >
            {busy ? (busyLabel ?? confirmLabel) : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
