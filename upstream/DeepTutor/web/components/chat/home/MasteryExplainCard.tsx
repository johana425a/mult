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

import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import InlineMarkdown from "@/components/common/InlineMarkdown";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import { apiFetch } from "@/lib/api";
import type { LearningFeedback } from "@/lib/mastery-explain";

const STATUS_LABELS: Record<string, string> = {
  correct: "正确",
  partial: "部分正确",
  wrong: "错误",
};

function statusLabel(status: string, t: (key: string, options?: Record<string, unknown>) => string): string {
  const key = status.trim().toLowerCase();
  return t(key, { defaultValue: STATUS_LABELS[key] ?? status });
}

const INLINE_OPTION_RE = /(?:^|\s)([A-D])[、.．)）]\s*([\s\S]*?)(?=\s+[A-D][、.．)）]|\s*$)/g;

function inlineOptions(text: string): string[] {
  return Array.from(text.matchAll(INLINE_OPTION_RE))
    .map((match) => `${match[1]}. ${match[2].trim()}`)
    .filter((line) => line.length > 3)
    .slice(0, 4);
}

interface DrillStatus {
  covered: number;
  total: number;
  complete: boolean;
  points?: Array<{
    point_id: string;
    covered: boolean;
    correct: boolean;
    answer: string;
    correct_answer: string;
  }>;
}

const NO_OPTIONS: string[] = [];

function withLabel(option: string, letter: string): string {
  return /^[A-D][.)、．）]/.test(option) ? option : `${letter}. ${option}`;
}

export interface MasteryExplainCardProps {
  /** What the learner is being asked to explain, in markdown. */
  prompt: string;
  /** The lesson, shown above the ask; on a reteach card it is the content. */
  teachingText?: string;
  /** The points a good explanation should cover. */
  focus: string[];
  /** Provenance line, printed as written (it is multi-line). */
  sourceFooter?: string;
  /** This card's answer has already been sent. */
  submitted?: boolean;
  /** The course went on below this card, so nothing waits for its answer. */
  replaced?: boolean;
  /**
   * Deliver the answer. Resolving marks the card submitted; rejecting leaves
   * it open with the learner's text intact, so a refused send is one click
   * from being retried.
   */
  onSubmit: (text: string) => void | Promise<void>;
  /** No turn can start right now (one is already streaming). */
  disabled?: boolean;
  /** Read-only knowledge explanation (no answer input). */
  /** explain | restate | chapter_test; changes only the card label. */
  kind?: string;
  readOnly?: boolean;
  /** Per-point rubric lines: point | status | correction. */
  rubric?: string;
  /** Structured feedback, rendered field by field. */
  feedback?: LearningFeedback;
  /** Micro-drill queue progress, e.g. "2/5". */
  progress?: string;
  /** Queue point id for a micro-drill result. */
  pointId?: string;
  /** Choice options for a micro drill. */
  options?: string[];
}

export const MasteryExplainCard = memo(function MasteryExplainCard({
  prompt,
  teachingText = "",
  focus,
  sourceFooter,
  submitted = false,
  replaced = false,
  onSubmit,
  disabled = false,
  readOnly = false,
  kind = "explain",
  rubric = "",
  feedback,
  progress = "",
  pointId = "",
  options = NO_OPTIONS,
}: MasteryExplainCardProps) {
  const { t } = useTranslation();
  const effectiveOptions = useMemo(
    () => (options.length ? options : inlineOptions(prompt)),
    [options, prompt],
  );
  const [text, setText] = useState("");
  const [sent, setSent] = useState(false);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [showVariant, setShowVariant] = useState(false);
  const [queueStatus, setQueueStatus] = useState<{ covered: number; total: number; complete: boolean } | null>(null);
  const [drillResult, setDrillResult] = useState<{ correct: boolean; answer: string } | null>(null);
  useEffect(() => {
    if (!progress) return;
    const pathId = window.location.pathname.match(/\/learning\/mastery\/([^/]+)/)?.[1] ?? "";
    if (!pathId) return;
    // Background status read: the shared client scopes it to the task's workspace.
    void apiFetch(`/api/mastery-paths/topics/${encodeURIComponent(pathId)}/micro-drill/status`, { skipAuthRedirect: true })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: DrillStatus | null) => {
        if (!data) return;
        setQueueStatus(data);
        if (!pointId || !Array.isArray(data.points)) return;
        // Opened again later: show what was answered. A point that is no longer
        // queued belongs to an older round, and nothing waits for its answer.
        const point = data.points.find((row) => row.point_id === pointId);
        if (point && !point.covered) return;
        setSent(true);
        if (point) {
          setText(point.answer);
          setDrillResult({ correct: point.correct, answer: point.correct_answer });
        }
      })
      .catch(() => undefined);
  }, [pointId, progress]);
  const summaryText = feedback?.summary ?? "";
  const answerText = feedback?.correctAnswer ?? "";
  const summaryDuplicatesAnswer =
    Boolean(summaryText && answerText) &&
    summaryText.replace(/\s+/g, " ").trim() ===
      answerText.replace(/\s+/g, " ").trim();
  const lessonInPrompt =
    Boolean(feedback && prompt) &&
    !answerText &&
    !feedback?.reasoningSteps?.length &&
    !feedback?.rubric?.length &&
    !feedback?.errorPattern;
  const textareaId = useId();
  const cardRef = useRef<HTMLDivElement>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const focusStartedRef = useRef(false);

  useEffect(() => {
    if (!feedback || !prompt || focusStartedRef.current) return;
    focusStartedRef.current = true;
    const focus = () => {
      if (document.querySelector('[data-mastery-grade-kind="question"]')) return;
      const cards = Array.from(
        document.querySelectorAll('[data-mastery-grade-card="true"]'),
      );
      if (cards[cards.length - 1] !== cardRef.current) return;
      const summary = summaryRef.current;
      if (!summary) return;
      const container = summary.closest(
        "[data-chat-scroll-root='true'], [data-chat-scroll-root]",
      ) as HTMLElement | null;
      if (!container) return;
      const offset =
        summary.getBoundingClientRect().top -
        container.getBoundingClientRect().top;
      if (offset < -4 || offset > 24) {
        container.scrollTop = Math.max(0, container.scrollTop + offset - 16);
      }
    };
    // The transcript auto-pins to the bottom on every streaming delta. A
    // single delayed scroll loses that race; keep re-focusing the summary
    // until it is actually at the top (or the user has moved it).
    const timer = window.setTimeout(() => {
      window.dispatchEvent(new Event("mastery-answer-focus"));
      focus();
    }, 400);
    const late = window.setTimeout(() => {
      window.dispatchEvent(new Event("mastery-answer-focus"));
      focus();
    }, 1200);
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(late);
    };
  }, [feedback, prompt]);

  // Either the host already knows this card was answered, or this browser sent
  // it just now. Both mean the same thing on screen.
  const done = submitted || sent;
  const locked = done || sending || disabled;
  const microLocked = progress ? sending || disabled : locked;
  const answer = text.trim();
  const points = useMemo(
    () => focus.filter((point) => point.trim().length > 0),
    [focus],
  );

  const handleSubmit = useCallback(() => {
    if (microLocked || !answer) return;
    setSending(true);
    setFailed(false);
    const pathId = window.location.pathname.match(/\/learning\/mastery\/([^/]+)/)?.[1] ?? "";
    const submitDirect = async () => {
      // Only a queued point has a key on the server. Everything else is read by
      // the tutor, so it goes out as the learner's own words and nothing more:
      // text added here would be judged as part of what they said (ADR 0029).
      if (!progress || !pathId) {
        const choice = effectiveOptions["ABCD".indexOf(answer)];
        await onSubmit(choice && answer.length === 1 ? withLabel(choice, answer) : answer);
        return;
      }
      const response = await apiFetch(
        `/api/mastery-paths/topics/${encodeURIComponent(pathId)}/micro-drill/result`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ point_id: pointId || undefined, answer }),
        },
      );
      if (!response.ok) throw new Error(`micro result failed: ${response.status}`);
      const result = await response.json();
      if (result.success === false) throw new Error("micro result refused");
      setDrillResult({
        correct: result.correct === true,
        answer: String(result.correct_answer ?? ""),
      });
      if (Number(result.total) > 0) {
        setQueueStatus({
          covered: Number(result.covered),
          total: Number(result.total),
          complete: Number(result.covered) >= Number(result.total),
        });
      }
    };
    void Promise.resolve()
      .then(submitDirect)
      .then(
        () => {
          setSent(true);
          setSending(false);
        },
        (error) => {
          console.error("mastery submit failed", error);
          setSending(false);
          setFailed(true);
        },
      );
  }, [answer, effectiveOptions, microLocked, onSubmit, pointId, progress]);

  const handleQuickAction = useCallback(
    (prompt: string) => {
      if (sending || disabled) return;
      setSending(true);
      setFailed(false);
      void Promise.resolve()
        .then(() => onSubmit(prompt))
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
    },
    [disabled, onSubmit, sending],
  );

  const status = drillResult
    ? drillResult.correct
      ? t("Correct")
      : `${t("Not quite")} · ${t("Answer: {{label}}", { label: drillResult.answer })}`
    : done
    ? t("Submitted")
    : sending
      ? t("Sending your answers…")
      : failed
        ? t("Not sent")
      : text.trim()
        ? ""
        : effectiveOptions.length
          ? t("Choose an answer to continue.")
          : t("Write your answer to continue.");

  return (
    <div ref={cardRef} data-mastery-explain-card="true" data-options-count={effectiveOptions.length} data-mastery-grade-card={feedback ? "true" : undefined} data-mastery-grade-kind={feedback ? "explain" : undefined} className="my-4 w-full scroll-mt-24">
      {!feedback && (kind === "restate" || kind === "chapter_test") ? (
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
          {kind === "restate"
            ? t("Restate", { defaultValue: "复述题" })
            : t("Chapter test", { defaultValue: "小章问答" })}
        </div>
      ) : null}
      {teachingText && !feedback ? (
        <div className="mb-3 text-[14.5px] leading-[1.85] text-[var(--foreground)]">
          <MarkdownRenderer content={teachingText} />
        </div>
      ) : null}
      <div className="mt-0.5 font-serif text-[15.5px] font-semibold leading-relaxed tracking-[-0.01em] text-[var(--foreground)]">
        {progress ? (
          <div className="mb-2 font-sans text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
            {queueStatus?.complete ? (
              t("All error points covered", { defaultValue: "全部错点已覆盖" })
            ) : (
              <>
                {t("Micro drill progress", { defaultValue: "错点补救" })} {queueStatus ? `${queueStatus.covered}/${queueStatus.total}` : progress}
              </>
            )}
          </div>
        ) : null}
        {/* A normal ask is one inline paragraph. A read-only reteach block is
            full Markdown (headings, steps, tables), so it needs the block
            renderer or every newline collapses into one run-on paragraph. */}
        {feedback ? (
          <div className="flex flex-col gap-3 pb-16">
            <div ref={summaryRef} className="flex scroll-mt-24 flex-col gap-3">
              {feedback.summary && !summaryDuplicatesAnswer ? <MarkdownRenderer content={feedback.summary} /> : null}
              {/* A lesson after a wrong answer arrives whole in ``prompt``. An
                  assessment also fills the fields below, and its ``prompt``
                  only repeats them. */}
              {lessonInPrompt ? (
                <div className="font-sans text-[14.5px] font-normal leading-[1.85]">
                  <MarkdownRenderer content={prompt} />
                </div>
              ) : null}
              {feedback.correctAnswer ? (
                <div className="rounded-md border border-[var(--border)] px-3 py-2">
                  <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                    {t("Correct answer")}
                  </div>
                  <MarkdownRenderer content={feedback.correctAnswer} />
                </div>
              ) : null}
            </div>
            {feedback.verdict === "wrong" ? (
              <div className="rounded-md border border-[var(--border)] px-2.5 py-1.5 text-[12px] text-[var(--muted-foreground)]">
                {t("This objective is back in learning; finish it before moving on.", {
                  defaultValue: "该目标已退回学习中，先补这一项。",
                })}
              </div>
            ) : null}
            {feedback.missing?.length ? (
              <div className="rounded-md border border-[var(--destructive)]/30 bg-[var(--destructive)]/5 px-3 py-2">
                <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                  {t("guidedLearning.missing", { defaultValue: "还差这几点" })}
                </div>
                <ul className="mt-1 list-disc pl-5">
                  {feedback.missing.map((item, index) => (
                    <li key={`${index}-${item}`} className="text-[13px] leading-relaxed">
                      {item}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {feedback.reasoningSteps?.length ? (
              <div>
                <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                  {t("Reasoning steps")}
                </div>
                <ol className="mt-1 list-decimal pl-5">
                  {feedback.reasoningSteps.map((step, index) => (
                    <li key={`${index}-${step}`}><MarkdownRenderer content={step} /></li>
                  ))}
                </ol>
              </div>
            ) : null}
            {feedback.rubric?.length ? (
              <details className="mt-1">
                <summary className="cursor-pointer select-none text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                  {t("Point-by-point ({{count}})", { count: feedback.rubric.length })}
                </summary>
                <ul className="mt-1 flex flex-col gap-1">
                  {feedback.rubric.map((row, index) => (
                    <li key={`${index}-${row.point}`} className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                      <span className="font-medium text-[var(--foreground)]">{row.point}</span>
                      {` — ${statusLabel(row.status, t)}`}
                      {row.correction ? `: ${row.correction}` : ""}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {feedback.errorPattern ? (
              <div>
                <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                  {t("Error pattern")}
                </div>
                <MarkdownRenderer content={feedback.errorPattern} />
              </div>
            ) : null}
            {feedback.variantQuestion ? (
              <div>
                {showVariant ? (
                  <>
                    <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                      {t("Variant question")}
                    </div>
                    <MarkdownRenderer content={feedback.variantQuestion} />
                  </>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => setShowVariant(true)}
                      className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px] font-medium text-[var(--foreground)] hover:bg-[var(--accent)]"
                    >
                      {t("Show variant question", { defaultValue: "查看变式题" })}
                    </button>
                    {replaced ? null : (
                      <button
                        type="button"
                        disabled={disabled || sending}
                        onClick={() =>
                          onSubmit(t("Give me a practice variant of this point, not graded."))
                        }
                        className="rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)] disabled:opacity-40"
                      >
                        {t("Generate variant question", { defaultValue: "生成变式题" })}
                      </button>
                    )}
                  </div>
                )}
              </div>
            ) : null}
            {feedback.nextActions?.length && !submitted && !replaced ? (
              <div className="mt-1 flex flex-wrap gap-2 rounded-lg border border-[var(--border)] bg-[var(--card)] p-2">
                {feedback.nextActions.map((action) => {
                  const label =
                    action === "micro_drill"
                      ? t("Only the top error point", { defaultValue: "只补最关键的 1 个错点" })
                      : action === "variant"
                        ? t("Variant question")
                        : t("I understand, continue");
                  const prompt =
                    action === "micro_drill"
                      ? t("Give me one micro-drill on the most important error point.")
                      : action === "variant"
                        ? t("Give me a practice variant of this point, not graded.")
                        : t("I understand. Let's continue.");
                  return (
                    <button
                      key={action}
                      type="button"
                      onClick={() => handleQuickAction(prompt)}
                      disabled={sending}
                      className="rounded-md border border-[var(--border)] px-3 py-1.5 text-[12px] transition-colors hover:bg-[var(--muted)] disabled:opacity-40"
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </div>
        ) : readOnly ? (
          <MarkdownRenderer content={prompt} />
        ) : (
          <InlineMarkdown content={prompt} />
        )}
      </div>

      {readOnly && !feedback && rubric.trim() ? (
        <div className="mt-3">
          <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
            {t("Point-by-point")}
          </div>
          <ul className="mt-1 flex flex-col gap-1">
            {rubric
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean)
              .map((line, index) => (
                <li key={`${index}-${line}`} className="flex gap-2 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                  <span aria-hidden="true" className="select-none">–</span>
                  <span className="min-w-0 flex-1"><InlineMarkdown content={line} /></span>
                </li>
              ))}
          </ul>
        </div>
      ) : null}

      {done && points.length > 0 ? (
        <div className="mt-3">
          <div className="text-[11px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
            {t("Scoring points")}
          </div>
          <ul className="mt-1 flex flex-col gap-1">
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
        </div>
      ) : null}

      {sourceFooter ? (
        <details className="mt-2 text-[11.5px] leading-relaxed text-[var(--muted-foreground)]">
          <summary className="cursor-pointer select-none">
            {t("Source notes ({{count}})", {
              count: sourceFooter.split("\n").filter((line) => line.trim().startsWith("- ")).length || 1,
            })}
          </summary>
          <div className="mt-1 whitespace-pre-line">{sourceFooter}</div>
        </details>
      ) : null}

      {!readOnly && !(replaced && !progress) ? (
        <>
      {!effectiveOptions.length ? (
        <label htmlFor={textareaId} className="sr-only">
          {t("Your answer")}
        </label>
      ) : null}
      {effectiveOptions.length ? (
        <div className="mb-2 flex flex-col gap-1">
          {effectiveOptions.map((option, index) => {
            const letter = "ABCD"[index] ?? String(index + 1);
            const body = option.replace(/^[A-D][.)]\s*/, "");
            return (
              <button
                key={option}
                type="button"
                disabled={microLocked || done}
                aria-label={letter}
                onClick={() => setText(letter)}
                className={`rounded-md border px-2.5 py-1 text-left text-[13px] ${
                  text.trim() === letter
                    ? "border-[var(--primary)] bg-[var(--accent)]"
                    : "border-[var(--border)] hover:bg-[var(--accent)]"
                } disabled:opacity-40`}
              >
                {letter}. {body}
              </button>
            );
          })}
        </div>
      ) : null}
      {effectiveOptions.length ? (
        text.trim() ? (
          <div className="mb-2 text-[11.5px] text-[var(--muted-foreground)]">
            {t("Selected: {{answer}}", { answer: text.trim() })}
          </div>
        ) : null
      ) : (
        <textarea
          id={textareaId}
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={t("Write your answer…")}
          rows={4}
          disabled={microLocked}
          className="mt-3 w-full resize-y rounded-lg border border-[var(--border)] bg-transparent px-2.5 py-2 text-[13.5px] leading-relaxed text-[var(--foreground)] outline-none transition-colors placeholder:text-[color-mix(in_srgb,var(--muted-foreground)_75%,transparent)] focus:border-[color-mix(in_srgb,var(--foreground)_35%,transparent)] disabled:opacity-60"
        />
      )}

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
        {done && progress && !submitted && !replaced ? (
          <button
            type="button"
            onClick={() =>
              handleQuickAction(
                queueStatus?.complete
                  ? t("Done. Let's continue.")
                  : t("Give me a micro-drill on the next error point."),
              )
            }
            disabled={sending || disabled}
            className="shrink-0 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {queueStatus?.complete
              ? t("Continue learning")
              : t("Next error point", { defaultValue: "继续下一个错点" })}
          </button>
        ) : done ? null : (
          <button
            type="button"
            onClick={handleSubmit}
            disabled={microLocked || !answer}
            className="shrink-0 rounded-md bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {t("Submit")}
          </button>
        )}
      </div>
        </>
      ) : null}
    </div>
  );
});

export default MasteryExplainCard;
