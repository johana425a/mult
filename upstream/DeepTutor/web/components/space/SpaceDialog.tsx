"use client";

import type { ReactNode } from "react";

import { useModalDialog } from "@/hooks/useModalDialog";

/** The window in which an answer style or a skill is read or written. */
export default function SpaceDialog({
  label,
  onClose,
  closeOnBackdrop = false,
  children,
}: {
  label: string;
  onClose: () => void;
  /** Only where nothing can be typed. */
  closeOnBackdrop?: boolean;
  children: ReactNode;
}) {
  const dialogRef = useModalDialog(onClose);
  return (
    <div
      data-anim="overlay"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--overlay)] p-4"
      onMouseDown={(event) => {
        if (closeOnBackdrop && event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--background)] shadow-2xl outline-none"
      >
        {children}
      </div>
    </div>
  );
}
