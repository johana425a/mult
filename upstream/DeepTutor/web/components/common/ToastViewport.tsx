"use client";

import { X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { calmToast } from "@/lib/learner-failure";
import { subscribeNotifications, type Notification } from "@/lib/notifications";

/**
 * Renders the toast stack in the bottom-right. Mounted once at the
 * workspace layout level — every call to `notify()` from anywhere in the
 * app appears here.
 *
 * Each toast lives for its own `durationMs`, then auto-dismisses. Users
 * can also dismiss manually via the X button. The viewport itself is
 * `aria-live="polite"` so assistive tech announces new toasts as they
 * arrive, without barging in on whatever the user was reading.
 */
export default function ToastViewport() {
  const { t, i18n } = useTranslation();
  const [toasts, setToasts] = useState<Notification[]>([]);

  useEffect(() => {
    return subscribeNotifications((incoming) => {
      // Last guard (ADR 0016): a learner never sees a red error toast or a
      // log sentence, code or key, whichever caller emitted it.
      const toast = {
        ...incoming,
        ...calmToast(incoming.message, incoming.tone, i18n?.language),
      };
      setToasts((prev) => [...prev, toast]);
      const timer = window.setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== toast.id));
      }, toast.durationMs);
      // No cleanup needed — listener stays alive for the component's life;
      // individual setTimeouts are GC'd after they fire.
      void timer;
    });
  }, [i18n]);

  const dismiss = (id: number) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  };

  return (
    <div
      role="status"
      aria-live="polite"
      aria-atomic="false"
      className="pointer-events-none fixed bottom-6 right-6 z-[200] flex flex-col gap-2"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          data-anim="toast"
          className={`pointer-events-auto flex max-w-sm items-start gap-3 rounded-xl border px-4 py-3 shadow-lg backdrop-blur-md ${toneClass(
            toast.tone,
          )}`}
        >
          <span className="flex-1 text-[13px] leading-relaxed">
            {toast.message}
            {toast.link && (
              <Link
                href={toast.link.href}
                onClick={() => dismiss(toast.id)}
                className="ml-2 whitespace-nowrap font-medium underline underline-offset-2"
              >
                {toast.link.label}
              </Link>
            )}
          </span>
          <button
            type="button"
            onClick={() => dismiss(toast.id)}
            className="rounded p-0.5 opacity-60 transition-opacity hover:opacity-100"
            aria-label={t("Dismiss")}
          >
            <X size={14} strokeWidth={1.8} />
          </button>
        </div>
      ))}
    </div>
  );
}

// A toast floats over anything, pictures included, so every tone sits on an
// opaque popover. (`bg-[var(--card)]/95` looks right but produces no CSS.)
function toneClass(tone: Notification["tone"]): string {
  switch (tone) {
    case "error":
      return "border-[color-mix(in_srgb,var(--destructive)_30%,transparent)] bg-[color-mix(in_srgb,var(--destructive)_8%,var(--popover))] text-[var(--destructive)]";
    case "success":
      return "border-[color-mix(in_srgb,var(--success)_30%,transparent)] bg-[color-mix(in_srgb,var(--success)_10%,var(--popover))] text-[var(--success-foreground)]";
    default:
      return "border-[var(--border)] bg-[var(--popover)] text-[var(--popover-foreground)]";
  }
}
