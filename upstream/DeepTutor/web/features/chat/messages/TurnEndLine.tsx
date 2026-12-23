"use client";

import Link from "next/link";
import { Info, Square } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  learnerFailureCopy,
  learnerStoppedText,
  type LearnerFailureKind,
} from "@/lib/learner-failure";

const FIXED_BY_CONNECTING: ReadonlySet<LearnerFailureKind> = new Set(["model_needed", "setup_needed", "model_missing", "address_wrong", "no_tools"]);

/** The way to the page that a line about a missing or refused model names. */
export function ConnectModelLink({ kind }: { kind: LearnerFailureKind }) {
  const { t } = useTranslation();
  if (!FIXED_BY_CONNECTING.has(kind)) return null;
  return (
    <Link
      href="/connect"
      prefetch={false}
      className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
    >
      {t("Connect model")}
    </Link>
  );
}

/**
 * One calm inline line for a turn that did not finish. Text comes only from
 * the learner-failure owner, so no backend code, provider sentence or i18n
 * key can reach the learner. The line never blocks the composer.
 */
export function TurnFailureLine({
  kind,
  language,
  autoRetried,
  partial,
  empty,
  onRetry,
  onContinue,
  failedTurnId,
  action,
}: {
  kind: LearnerFailureKind;
  action?: "regenerate" | "resend";
  language?: string;
  autoRetried?: boolean;
  partial?: boolean;
  empty?: boolean;
  onRetry?: () => void;
  /** Resume the turn's saved task where it stopped (keeps tool results). */
  onContinue?: () => void;
  failedTurnId?: string;
}) {
  const { i18n } = useTranslation();
  const copy = learnerFailureCopy({
    kind,
    language: i18n?.language || language,
    autoRetried,
    partial,
    empty,
    canRetry: Boolean(onRetry),
    canContinue: Boolean(onContinue),
    action,
  });
  return (
    <div
      role="status"
      data-turn-failure={kind}
      data-orphaned-failed-turn={failedTurnId}
      className="mt-3 flex w-full max-w-[min(560px,92%)] items-center gap-2 rounded-xl border border-[var(--border)] bg-[var(--muted)]/40 px-3 py-2"
    >
      <Info className="h-4 w-4 shrink-0 text-[var(--muted-foreground)]" aria-hidden="true" />
      <span className="min-w-0 flex-1 text-[12px] leading-[1.5] text-[var(--foreground)]">
        {copy.text}
      </span>
      <ConnectModelLink kind={kind} />
      {onContinue ? (
        <button
          type="button"
          data-turn-continue="true"
          onClick={onContinue}
          className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
        >
          {copy.continueLabel}
        </button>
      ) : null}
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className={onContinue
            ? "shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60"
            : "shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"}
        >
          {copy.actionLabel}
        </button>
      ) : null}
    </div>
  );
}

/** Says that the learner stopped this turn. One that wrote nothing offers to ask again. */
export function StoppedLine({ language, onRegenerate }: { language?: string; onRegenerate?: () => void }) {
  const { t, i18n } = useTranslation();
  return (
    <div role="status" className="mt-3 flex items-center gap-2 text-sm text-[var(--muted-foreground)]">
      <Square className="h-3.5 w-3.5" aria-hidden="true" />
      <span>{learnerStoppedText(i18n?.language || language)}</span>
      {onRegenerate ? (
        <button
          type="button"
          onClick={onRegenerate}
          className="shrink-0 rounded-md px-2 py-1 text-[11.5px] font-medium text-[var(--primary)] hover:bg-[var(--primary)]/10"
        >
          {t("Regenerate")}
        </button>
      ) : null}
    </div>
  );
}
