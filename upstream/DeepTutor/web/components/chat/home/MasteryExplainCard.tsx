"use client";

/**
 * The answer card for a mastery explanation: "explain this back to me".
 *
 * Its sibling `MasteryQuestionCard` is a question on a page — a rule down the
 * left margin, a prompt, and lines of text to pick from, because a graded
 * question *is* a choice between bodies of text. An explanation is not a
 * choice: it is a paragraph the learner writes, so it renders as a plain block
 * in the transcript — no card frame, no left rule, nothing that would make
 * prose look like a form. The prompt, the points a good answer covers, and a
 * box to write in.
 *
 * Submitting sends nothing to a grading endpoint. The answer leaves as the
 * learner's next ordinary message (the host decides how), which is exactly
 * what typing it into the composer would do — so this card has no verdict to
 * show, only "submitted".
 */

import { memo, useCallback, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import InlineMarkdown from "@/components/common/InlineMarkdown";

export interface MasteryExplainCardProps {
  /** What the learner is being asked to explain, in markdown. */
  prompt: string;
  /** The points a good explanation should cover. */
  focus: string[];
  /** Provenance line, printed as written (it is multi-line). */
  sourceFooter?: string;
  /** This card's answer has already been sent. */
  submitted?: boolean;
  /**
   * Deliver the answer. Resolving marks the card submitted; rejecting leaves
   * it open with the learner's text intact, so a refused send is one click
   * from being retried.
   */
  onSubmit: (text: string) => void | Promise<void>;
  /** No turn can start right now (one is already streaming). */
  disabled?: boolean;
}

export const MasteryExplainCard = memo(function MasteryExplainCard({
  prompt,
  focus,
  sourceFooter,
  submitted = false,
  onSubmit,
  disabled = false,
}: MasteryExplainCardProps) {
  const { t } = useTranslation();
  const [text, setText] = useState("");
  const [sent, setSent] = useState(false);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState(false);
  const textareaId = useId();

  // Either the host already knows this card was answered, or this browser sent
  // it just now. Both mean the same thing on screen.
  const done = submitted || sent;
  const locked = done || sending || disabled;
  const answer = text.trim();
  const points = useMemo(
    () => focus.filter((point) => point.trim().length > 0),
    [focus],
  );

  const handleSubmit = useCallback(() => {
    if (locked || !answer) return;
    setSending(true);
    setFailed(false);
    // `Promise.resolve().then(() => onSubmit(...))` rather than passing the
    // call's result: a synchronous throw from the host would otherwise escape
    // the chain and leave the card stuck on "sending".
    void Promise.resolve()
      .then(() => onSubmit(answer))
      .then(
        () => {
          setSent(true);
          setSending(false);
        },
        () => {
          setSending(false);
          setFailed(true);
        },
      );
  }, [answer, locked, onSubmit]);

  const status = done
    ? t("Submitted")
    : sending
      ? t("Sending your answers…")
      : failed
        ? t("Not sent")
        : t("Write your answer to continue.");

  return (
    <div className="my-4 w-full">
      <div className="mt-0.5 font-serif text-[15.5px] font-semibold leading-relaxed tracking-[-0.01em] text-[var(--foreground)]">
        {/* The ask is one inline paragraph by contract (the tool refuses line
            breaks), so it renders as phrasing content in the same face the
            quiz card uses for its stem. */}
        <InlineMarkdown content={prompt} />
      </div>

      {points.length > 0 ? (
        // No label: the prompt just said what to explain, and a second heading
        // ("cover these points") would be the card explaining itself. The
        // markers are dashes, not a numbered or checked list — nothing here is
        // a step to tick off.
        <ul className="mt-2 flex flex-col gap-1">
          {points.map((point, index) => (
            <li
              key={`${index}-${point}`}
              className="flex gap-2 text-[13px] leading-relaxed text-[var(--muted-foreground)]"
            >
              <span aria-hidden="true" className="select-none">
                –
              </span>
              <span className="min-w-0 flex-1">
                <InlineMarkdown content={point} />
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {sourceFooter ? (
        // Provenance, in the reader's own line breaks: "p. 12 · Textbook" on
        // one line and the retrieval note on the next are two facts, not one
        // sentence. Small and quiet so it annotates the ask instead of
        // competing with it.
        <div className="mt-2 whitespace-pre-line text-[11.5px] leading-relaxed text-[var(--muted-foreground)]">
          {sourceFooter}
        </div>
      ) : null}

      <label htmlFor={textareaId} className="sr-only">
        {t("Your answer")}
      </label>
      <textarea
        id={textareaId}
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder={t("Write your answer…")}
        rows={4}
        disabled={locked}
        className="mt-3 w-full resize-y rounded-lg border border-[var(--border)] bg-transparent px-2.5 py-2 text-[13.5px] leading-relaxed text-[var(--foreground)] outline-none transition-colors placeholder:text-[color-mix(in_srgb,var(--muted-foreground)_75%,transparent)] focus:border-[color-mix(in_srgb,var(--foreground)_35%,transparent)] disabled:opacity-60"
      />

      <div className="mt-2 flex items-center justify-between gap-3">
        <span
          aria-live="polite"
          className={
            "text-[11px] " +
            (failed
              ? "text-[var(--destructive)]"
              : "text-[var(--muted-foreground)]")
          }
        >
          {status}
        </span>
        {done ? null : (
          <button
            type="button"
            onClick={handleSubmit}
            disabled={locked || !answer}
            className="shrink-0 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t("Submit")}
          </button>
        )}
      </div>
    </div>
  );
});

export default MasteryExplainCard;
