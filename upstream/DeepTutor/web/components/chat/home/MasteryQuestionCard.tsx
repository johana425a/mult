"use client";

/**
 * The answer card for a mastery question.
 *
 * Its sibling `AskUserOptions` exists to unblock a decision: it shows a label
 * and, under it, whatever else the model wanted to say about that choice. A
 * mastery question does not fit that — its options *are* bodies of text, and
 * they are numbered — so the generic card printed the letter twice, once as
 * the badge and once as the label, above the answer it was labelling.
 *
 * The look follows the rule the mastery surface already set for itself (see
 * `mastery-theme.css`): state is carried by *form*, not by a skin. So there is
 * no boxed panel, no filled rows and no coloured verdict banner — a question
 * is a rule down the left margin, a prompt, and lines of text you can pick.
 * The rule is what changes: neutral while it is the learner's move, primary or
 * destructive once the gate has ruled. It should read like a question on a
 * page, not like a form to fill in.
 */

import { memo, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import InlineMarkdown from "@/components/common/InlineMarkdown";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import { apiFetch } from "@/lib/api";
import { useCardSubmission } from "@/hooks/use-card-submission";
import { REPLY_NOT_DELIVERED } from "@/lib/ask-user-state";
import { browserStorage } from "@/shared/storage";
import type {
  MasteryGradeResult,
  MasteryQuestion,
} from "@/lib/mastery-question";

/** Difficulty is a three-point scale; anything else is not shown. */
const DIFFICULTY_LABELS: Record<string, string> = {
  easy: "Easy",
  medium: "Medium",
  hard: "Hard",
};

type OptionState = "idle" | "picked" | "correct" | "wrong";

function OptionRow({
  option,
  index,
  state,
  disabled,
  onPick,
}: {
  option: { label: string; body: string };
  index: number;
  state: OptionState;
  disabled: boolean;
  onPick: () => void;
}) {
  const letter = option.label || String.fromCharCode(65 + index);
  // The marker carries the state on its own: outline → filled, in whatever
  // colour the verdict gives it. The row never becomes a coloured block.
  const marker =
    state === "correct" || state === "picked"
      ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
      : state === "wrong"
        ? "border-[var(--destructive)] bg-[var(--destructive)] text-[var(--destructive-foreground)]"
        : "border-[var(--border)] text-[var(--muted-foreground)] group-hover:border-[color-mix(in_srgb,var(--foreground)_35%,transparent)] group-hover:text-[var(--foreground)]";
  const body =
    state === "wrong"
      ? "text-[var(--muted-foreground)]"
      : "text-[var(--foreground)]";
  return (
    <button
      type="button"
      onClick={onPick}
      disabled={disabled}
      className={
        "group -mx-2 flex items-baseline gap-3 rounded-lg px-2 py-1.5 text-left transition-colors " +
        (disabled
          ? "cursor-default"
          : "hover:bg-[color-mix(in_srgb,var(--foreground)_3.5%,transparent)]")
      }
    >
      <span
        className={
          "relative top-px flex h-[19px] w-[19px] shrink-0 items-center justify-center rounded-full border text-[10.5px] font-semibold transition-colors " +
          marker
        }
      >
        {letter}
      </span>
      {/* The body is the option. It is never printed beside its own letter. */}
      <span className={"min-w-0 flex-1 text-[13.5px] leading-relaxed " + body}>
        <InlineMarkdown content={option.body} />
      </span>
    </button>
  );
}

export const MasteryQuestionCard = memo(function MasteryQuestionCard({
  question,
  grade,
  answered,
  skipped,
  submittedAnswer,
  onSubmit,
  onSkip,
  onChallenge,
}: {
  question: MasteryQuestion;
  /** The gate's ruling, once it has been made. */
  grade: MasteryGradeResult | null;
  /** The learner has already answered this card (this turn or an earlier one). */
  answered: boolean;
  /** The learner dropped this question; the engine closed it ungraded. */
  skipped?: boolean;
  /** What they answered, when the transcript knows it. */
  submittedAnswer: string;
  onSubmit: (payload: {
    text?: string;
    answers?: Array<{ questionId: string; text: string }>;
  }) => void | boolean | Promise<void | boolean>;
  /** Drop this question and let the tutor move on. Absent where the surface
   *  cannot start a turn of its own, which hides the control entirely. */
  onSkip?: (questionId: string) => void | boolean | Promise<void | boolean>;
  onChallenge?: (questionId: string) => void | boolean | Promise<void | boolean>;
}) {
  const { t, i18n } = useTranslation();
  const [picked, setPicked] = useState<string>("");
  const [skipping, setSkipping] = useState(false);
  const [sourceUnavailable, setSourceUnavailable] = useState(false);
  const [glossaryHidden, setGlossaryHidden] = useState(false);
  const [glossarySaving, setGlossarySaving] = useState(false);
  const [freeText, setFreeText] = useState("");
  const [freeSelected, setFreeSelected] = useState(false);
  const { sending, failed: sendFailed, submit } = useCardSubmission(onSubmit);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const gradeRef = useRef<HTMLDivElement>(null);
  const focusStartedRef = useRef(false);
  const gradeStorageKey = `mastery:last-graded:${typeof window === "undefined" ? "" : window.location.pathname}`;

  useEffect(() => {
    if (!grade || !answered) return;
    browserStorage.writeRaw("session", gradeStorageKey, question.questionId);
  }, [answered, grade, gradeStorageKey, question.questionId]);

  useEffect(() => {
    if (!grade || focusStartedRef.current) return;
    focusStartedRef.current = true;
    if (cardRef.current) cardRef.current.dataset.mqFocus = "running";
    const focus = () => {
      const target = cardRef.current;
      if (!target) return;
      const lastGraded = browserStorage.readRaw("session", gradeStorageKey) || "";
      if (lastGraded && lastGraded !== question.questionId) return;
      const container = target.closest(
        "[data-chat-scroll-root='true'], [data-chat-scroll-root]",
      ) as HTMLElement | null;
      if (!container) return;
      const offset =
        target.getBoundingClientRect().top -
        container.getBoundingClientRect().top;
      container.scrollTop = Math.max(0, container.scrollTop + offset - 16);
    };
    const timer = window.setTimeout(() => {
      window.dispatchEvent(new Event("mastery-answer-focus"));
      focus();
      if (cardRef.current) cardRef.current.dataset.mqFocus = "done";
    }, 400);
    const late = window.setTimeout(() => {
      window.dispatchEvent(new Event("mastery-answer-focus"));
      focus();
    }, 1200);
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(late);
    };
  }, [grade]);

  useEffect(() => {
    if (freeSelected) textareaRef.current?.focus();
  }, [freeSelected]);

  const hasChoices = question.options.length > 0;
  const brokenChoice = question.questionType === "choice" && !hasChoices;
  const usesFreeText = freeSelected || (!hasChoices && !brokenChoice);
  const answer = usesFreeText ? freeText.trim() : picked;
  // Skipping settles the card exactly as answering does: the engine closed the
  // question, so there is nothing left on it to send.
  const settled = answered || skipped === true;
  const ungraded = grade?.result === "ungraded";
  const locked = settled || sending || skipping;

  const handleSkip = useCallback(() => {
    if (locked || !onSkip) return;
    setSkipping(true);
    void Promise.resolve(onSkip(question.questionId)).then((accepted) => {
      // Same rule as an answer: only an explicit refusal reopens the card.
      if (accepted === false) setSkipping(false);
    });
  }, [locked, onSkip, question.questionId]);

  const handleGlossary = useCallback(
    async (action: "use" | "keep" | "ignore", term: string, canonical: string) => {
      setGlossarySaving(true);
      try {
        await apiFetch("/api/app/glossary/confirm", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            scope: question.glossaryScope,
            term,
            canonical,
            action,
          }),
        });
        setGlossaryHidden(true);
      } finally {
        setGlossarySaving(false);
      }
    },
    [question.glossaryScope],
  );

  const handleSubmit = useCallback(() => {
    if (locked || !answer || sourceUnavailable) return;
    void submit({
      text: answer,
      answers: [{ questionId: question.questionId, text: answer }],
    });
  }, [answer, locked, sourceUnavailable, submit, question.questionId]);

  // Which answer to treat as the learner's, preferring what the graded record
  // committed over what this browser happens to remember.
  const learnerAnswer = grade?.learnerAnswer || submittedAnswer || answer;
  const difficultyLabel = DIFFICULTY_LABELS[question.difficulty] ?? "";
  const meta = [
    question.objectiveName,
    difficultyLabel ? t(difficultyLabel) : "",
    question.attempt > 1
      ? t("Attempt {{count}}", { count: question.attempt })
      : "",
  ].filter(Boolean);

  // The rule down the left margin is the whole status indicator.
  const rule = ungraded ? "border-dashed border-[var(--border)]" : grade
    ? grade.isCorrect
      ? "border-[var(--primary)]"
      : "border-[var(--destructive)]"
    : skipped
      ? // Closed, but nothing was judged — a dashed rule says "set aside"
        // where a solid one would claim a verdict that was never made.
        "border-dashed border-[var(--border)]"
      : "border-[var(--border)]";

  const optionState = (option: { label: string }): OptionState => {
    if (grade) {
      if (ungraded) return "idle";
      if (option.label && option.label === grade.correctLabel) return "correct";
      if (option.label && option.label === learnerAnswer && !grade.isCorrect)
        return "wrong";
      return "idle";
    }
    if (settled) return option.label === learnerAnswer ? "picked" : "idle";
    return !freeSelected && option.label === picked ? "picked" : "idle";
  };

  const fallbackLeadIn = i18n.language?.toLowerCase().startsWith("zh")
    ? "先复习这一项。"
    : "Let's review this one.";
  const leadInText = question.leadIn || (question.leadInVersion === 1 ? fallbackLeadIn : "");

  if (brokenChoice) {
    const zh = i18n.language?.toLowerCase().startsWith("zh");
    return (
      <div
        data-mastery-grade-card="true"
        className="my-3 rounded-md border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-3 py-2.5"
      >
        <div className="text-[13px] text-[var(--foreground)]">
          {zh ? "这张题卡缺少选项，无法作答。" : "This question card has no options."}
        </div>
        {onSkip ? (
          <button
            type="button"
            onClick={handleSkip}
            disabled={locked || skipping}
            className="mt-2 rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium hover:bg-[var(--accent)]"
          >
            {zh ? "跳过这道卡并继续" : "Skip this card"}
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <>
      {question.teachingText && !question.teachingAfter && !grade ? (
        <div className="mt-4 mb-3 text-[14.5px] leading-[1.85] text-[var(--foreground)]">
          <MarkdownRenderer content={question.teachingText} />
        </div>
      ) : null}
      {question.sourceFooter && (grade || !question.teachingAfter) ? (
        <details className="mb-3 text-[11.5px] leading-relaxed text-[var(--muted-foreground)]">
          <summary className="cursor-pointer select-none">
            {t("Source notes ({{count}})", {
              count: question.sourceFooter.split("\n").filter((line) => line.trim().startsWith("- ")).length || 1,
            })}
          </summary>
          <div className="mt-1 whitespace-pre-line">{question.sourceFooter}</div>
        </details>
      ) : null}
      {!glossaryHidden && question.glossaryWarnings.length > 0 ? (
        <div className="mb-3 rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-[12px] text-[var(--foreground)]">
          <div className="font-medium">{t("Suspected OCR term")}</div>
          {question.glossaryWarnings.map((warning) => (
            <div key={warning.term} className="mt-1 flex flex-wrap items-center gap-2">
              <span>
                <span className="font-mono">{warning.term}</span>
                {warning.canonical ? <span> → {warning.canonical}</span> : null}
              </span>
              {warning.canonical ? (
                <button
                  type="button"
                  disabled={glossarySaving}
                  onClick={() => void handleGlossary("use", warning.term, warning.canonical)}
                  className="rounded border border-[var(--border)] px-2 py-0.5 text-[11px]"
                >
                  {t("Use {{term}}", { term: warning.canonical })}
                </button>
              ) : null}
              <button
                type="button"
                disabled={glossarySaving}
                onClick={() => void handleGlossary("keep", warning.term, warning.canonical)}
                className="rounded border border-[var(--border)] px-2 py-0.5 text-[11px]"
              >
                {t("Keep original")}
              </button>
              <button
                type="button"
                disabled={glossarySaving}
                onClick={() => void handleGlossary("ignore", warning.term, warning.canonical)}
                className="rounded border border-[var(--border)] px-2 py-0.5 text-[11px]"
              >
                {t("Ignore")}
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <div ref={cardRef} data-mastery-question-id={question.questionId} data-mastery-grade-card={grade ? "true" : undefined} data-mastery-graded={grade ? "true" : undefined} data-mastery-grade-kind={grade ? "question" : undefined} className={"my-4 border-l-2 pl-4 transition-colors sm:pl-5 " + rule}>
      {leadInText ? (
        <div className="mb-2 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
          <InlineMarkdown content={leadInText} />
        </div>
      ) : null}
      {meta.length > 0 ? (
        <div className="text-[11px] leading-5 text-[var(--muted-foreground)]">
          {meta.join(" · ")}
        </div>
      ) : null}

      <div className={"mt-0.5 font-serif text-[15.5px] font-semibold leading-relaxed tracking-[-0.01em] text-[var(--foreground)] " + (grade ? "hidden" : "")}>
        <InlineMarkdown content={question.prompt} />
      </div>
      {question.visual && <div className="mt-3 space-y-2 text-xs text-[var(--muted-foreground)]">
        <p>{grade?.independent === false || question.visual.hintsUsed || question.visual.answerCues !== "none" ? t("Guided visual practice — this does not demonstrate independent mastery.") : t("Visual practice with the original source.")}</p>
        {sourceUnavailable && <p role="alert">{t("The source image is unavailable. Open the source or ask your tutor to inspect its current version.")}</p>}
        {question.visual.keyStatus !== "verified" && <p>{t("The reference key is uncertain. This practice will remain ungraded.")}</p>}
        {question.visual.pixelsInspected === false && <p>{t("Current model input has no verified source pixels. Retrieve the image again with a vision-capable model before grading.")}</p>}
        {question.visual.sources.map((source, index) => <figure key={`${source.imageUrl}-${index}`}>
          {/* Authenticated source endpoints need the browser's own cookies. */}
          <a href={source.imageUrl} target="_blank" rel="noreferrer"><img src={source.imageUrl} alt={t("Original source evidence")} onError={() => setSourceUnavailable(true)} className="max-h-80 max-w-full object-contain" /></a>
          <figcaption><a className="underline" href={source.url} target="_blank" rel="noreferrer">{source.sourcePath}{source.page ? ` · ${t("Page")} ${source.page}` : ""}</a></figcaption>
        </figure>)}
      </div>}

      {hasChoices ? (
        <div className={"mt-2.5 flex flex-col gap-0.5 " + (grade ? "hidden" : "")}>
          {question.options.map((option, idx) => (
            <OptionRow
              key={`${option.label}-${idx}`}
              option={option}
              index={idx}
              state={optionState(option)}
              disabled={locked}
              onPick={() => {
                setFreeSelected(false);
                setPicked(option.label);
              }}
            />
          ))}
        </div>
      ) : null}

      {question.allowFreeText && !settled ? (
        <div className="mt-1.5">
          {freeSelected || !hasChoices ? (
            <textarea
              ref={textareaRef}
              value={freeText}
              onChange={(event) => setFreeText(event.target.value)}
              placeholder={t("Write your answer…")}
              rows={hasChoices ? 2 : 3}
              disabled={locked}
              className="w-full resize-y rounded-lg border border-[var(--border)] bg-transparent px-2.5 py-2 text-[13.5px] leading-relaxed text-[var(--foreground)] outline-none transition-colors placeholder:text-[color-mix(in_srgb,var(--muted-foreground)_75%,transparent)] focus:border-[color-mix(in_srgb,var(--foreground)_35%,transparent)] disabled:opacity-60"
            />
          ) : (
            <button
              type="button"
              onClick={() => setFreeSelected(true)}
              disabled={locked}
              className="-mx-2 flex items-baseline gap-3 rounded-lg px-2 py-1.5 text-left text-[13px] text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_3.5%,transparent)] hover:text-[var(--foreground)] disabled:cursor-default"
            >
              <span className="relative top-px flex h-[19px] w-[19px] shrink-0 items-center justify-center rounded-full border border-dashed border-[var(--border)] text-[10.5px] font-semibold">
                +
              </span>
              {t("Answer in my own words")}
            </button>
          )}
        </div>
      ) : null}

      {/* The ruling, as prose under a hairline — not another coloured panel. */}
      {grade ? (
        <div ref={gradeRef} className="sticky top-0 z-20 mt-3 border-t border-[var(--border)] bg-[var(--background)] pt-2.5 scroll-mt-24">
          <div className="text-[12.5px] leading-relaxed">
            <span
              className={
                "font-semibold " +
                (ungraded ? "text-[var(--muted-foreground)]" : grade.isCorrect
                  ? "text-[var(--primary)]"
                  : "text-[var(--destructive)]")
              }
            >
              {ungraded ? t("Ungraded — mastery unchanged") : grade.isCorrect ? t("Correct") : t("Not quite")}
            </span>
            {!ungraded && !grade.isCorrect && grade.correctLabel ? (
              <span className="text-[var(--foreground)]">
                {" · "}
                {t("Answer: {{label}}", { label: grade.correctLabel })}
              </span>
            ) : null}
          </div>
          {grade.isCorrect && grade.independent === false && !question.visual ? (
            <div className="mt-1 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
              {t("This one does not count towards mastery: the lesson, a hint or the same question came just before.")}
            </div>
          ) : null}
          {!grade.isCorrect && !question.teachingText ? (
            <div className="mt-2 text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
              {t("Knowledge explanation")}
            </div>
          ) : null}
          {grade.explanation ? (
            <div className="mt-1 text-[12.5px] leading-relaxed text-[var(--muted-foreground)]">
              <InlineMarkdown content={grade.explanation} />
            </div>
          ) : null}
          {!grade.isCorrect && question.teachingText ? (
            <div className="mt-3 border-t border-[var(--border)] pt-3">
              <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                {t("Knowledge explanation")}
              </div>
              <div className="mt-1 text-[13px] leading-relaxed text-[var(--foreground)]">
                <MarkdownRenderer content={question.teachingText} />
              </div>
            </div>
          ) : null}
          {grade.isCorrect && question.teachingText ? (
            <details className="mt-3 border-t border-[var(--border)] pt-3">
              <summary className="cursor-pointer select-none text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                {t("Knowledge explanation")}
              </summary>
              <div className="mt-1 text-[13px] leading-relaxed text-[var(--foreground)]">
                <MarkdownRenderer content={question.teachingText} />
              </div>
            </details>
          ) : null}
          {onChallenge && <button type="button" className="mt-2 text-xs underline" onClick={() => onChallenge(question.questionId)}>{t("Review or challenge this assessment")}</button>}
        </div>
      ) : null}

      {/* Footer: only while the question is still the learner's move. */}
      {!settled ? (
        <div className="mt-3 flex items-center justify-between gap-3">
          <span
            className={
              "text-[11px] " +
              (sendFailed
                ? "text-[var(--destructive)]"
                : "text-[var(--muted-foreground)]")
            }
          >
            {sending
              ? t("Sending your answers…")
              : sendFailed
                ? t(REPLY_NOT_DELIVERED)
                : hasChoices
                  ? t("Pick the option you think is right.")
                  : t("Write your answer to continue.")}
          </span>
          <div className="flex shrink-0 items-center gap-1">
            {/* Not a dead end: the engine holds one open question per path, so
                without this the tutor's next question is this same one again.
                Quiet, because skipping is the rarer move. */}
            {onSkip ? (
              <button
                type="button"
                onClick={handleSkip}
                disabled={locked}
                className="rounded-md px-2 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:bg-[color-mix(in_srgb,var(--foreground)_4%,transparent)] hover:text-[var(--foreground)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {skipping ? t("Skipping…") : t("Skip this one")}
              </button>
            ) : null}
            <button
              type="button"
              onClick={handleSubmit}
              disabled={locked || !answer || sourceUnavailable}
              className="rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {t("Submit")}
            </button>
          </div>
        </div>
      ) : skipped ? (
        <div className="mt-2.5 text-[11px] text-[var(--muted-foreground)]">
          {t("Skipped — no attempt was recorded for this question.")}
        </div>
      ) : !grade ? (
        <div className="mt-2.5 text-[11px] text-[var(--muted-foreground)]">
          {t("Answer submitted — your tutor is checking it.")}
        </div>
      ) : null}
      </div>
    </>
  );
});

export default MasteryQuestionCard;
