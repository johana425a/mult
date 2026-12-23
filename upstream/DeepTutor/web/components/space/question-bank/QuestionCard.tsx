"use client";

import { useState } from "react";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import Link from "next/link";
import { useTranslation } from "react-i18next";
import {
  Bookmark,
  CheckCheck,
  ExternalLink,
  MessageSquare,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { apiUrl } from "@/lib/api";
import type {
  NotebookAnswerImage,
  NotebookCategory,
  NotebookEntry,
} from "@/lib/notebook-api";
import { isPaused, optionMark } from "@/lib/question-bank-answers";
import { bookRoute, masterySessionRoute } from "@/lib/learning-routes";
import CategoryMenu from "./CategoryMenu";
import {
  answerMarkdown,
  practiceAnswer,
  practiceMarkdown,
  practiceOptionText,
} from "@/lib/practice-content";
import Tooltip from "@/shared/ui/Tooltip";
import { interfaceLocale } from "@/lib/datetime";
import { DIFFICULTY_LABEL_KEYS } from "@/lib/quiz-types";
import { ASSESSMENT_SOURCE_LABELS } from "@/lib/assessment-sources";
import { VERDICT_BADGES, entryVerdict } from "@/lib/quiz-verdict";

const ASSESSMENT_TYPE_LABELS: Record<string, string> = {
  quiz: "Quiz",
  focus_check: "Focus Check",
  qualitative: "Qualitative",
  review: "Review_learning",
};

const QUESTION_TYPE_LABELS: Record<string, string> = {
  choice: "Single Choice",
  short: "Short Answer",
  open: "Short Answer",
  written: "Written Answer",
  concept: "Concept Check",
  fill_in_blank: "Fill in the Blank",
  single_choice: "Single Choice",
  multiple_choice: "Single Choice",
  mcq: "Single Choice",
  multi_choice: "Multiple Select",
  true_false: "True or False",
  fill_blank: "Fill in the Blank",
  short_answer: "Short Answer",
  free_response: "Short Answer",
  essay: "Short Answer",
  coding: "Coding",
};

const TREND_LABELS: Record<NotebookEntry["score_trend"], string> = {
  new: "First Attempt",
  improved: "Improved",
  declined: "Declined",
  unchanged: "Unchanged",
};

interface QuestionCardProps {
  entry: NotebookEntry;
  mistakesOnly?: boolean;
  collapseAnswers?: boolean;
  categories: NotebookCategory[];
  selected: boolean;
  disabled: boolean;
  onToggleSelected: () => void;
  onToggleBookmark: () => void;
  onToggleResolved: () => void;
  onDelete: () => void;
  onFile: (categoryId: number) => Promise<boolean>;
  onUnfile: (categoryId: number) => Promise<boolean>;
  onCreateAndFile: (name: string) => Promise<boolean>;
}

function AnswerBlock({
  label,
  body,
  images = [],
  tone,
  questionType,
}: {
  label: string;
  body: string;
  images?: NotebookAnswerImage[];
  tone: "correct" | "wrong" | "neutral";
  /** Left out for text that is no answer, such as a judgement. */
  questionType?: string;
}) {
  const toneClass =
    tone === "wrong"
      ? "border-red-200/60 bg-red-50/40 dark:border-red-900/40 dark:bg-red-950/15"
      : tone === "correct"
        ? "border-green-200/60 bg-green-50/40 dark:border-green-900/40 dark:bg-green-950/15"
        : "border-[var(--border)] bg-[var(--muted)]/30";
  const labelClass =
    tone === "wrong"
      ? "text-red-500 dark:text-red-400"
      : tone === "correct"
        ? "text-green-600 dark:text-green-400"
        : "text-[var(--muted-foreground)]";

  return (
    <div className={`rounded-lg border px-3 py-2 ${toneClass}`}>
      <div className={`mb-1 text-[10.5px] font-medium uppercase tracking-wide ${labelClass}`}>
        {label}
      </div>
      <div className="text-[13px] text-[var(--foreground)]">
        {body ? (
          <MarkdownRenderer
            content={answerMarkdown(questionType, body)}
            variant="prose"
            className="text-[13px] leading-relaxed"
            enableMath
          />
        ) : images.length === 0 ? (
          <span className="text-[var(--muted-foreground)]">—</span>
        ) : null}
        {images.map((image, index) => (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={image.id || image.url || index}
            src={/^(https?:|data:|blob:)/i.test(image.url) ? image.url : apiUrl(image.url)}
            alt={image.filename}
            loading="lazy"
            className="mt-2 max-h-96 max-w-full rounded-md border border-[var(--border)] object-contain"
          />
        ))}
      </div>
    </div>
  );
}

/**
 * One bank entry.
 *
 * Reading comes first — question, what was answered, what was right — and
 * the organising controls sit in the header where they are reachable
 * without scrolling past the explanation.
 */
export default function QuestionCard({
  entry,
  mistakesOnly = false,
  collapseAnswers = false,
  categories,
  selected,
  disabled,
  onToggleSelected,
  onToggleBookmark,
  onToggleResolved,
  onDelete,
  onFile,
  onUnfile,
  onCreateAndFile,
}: QuestionCardProps) {
  const { t } = useTranslation();
  const [answersVisible, setAnswersVisible] = useState(!collapseAnswers);
  const [now] = useState(() => Date.now());
  const options = entry.options || {};
  const hasOptions = Object.keys(options).length > 0;
  const filed = entry.categories || [];
  const result = entryVerdict(entry);
  const badge = VERDICT_BADGES[result];
  const picked = entry.picked_options ?? [];
  const known = entry.right_options ?? [];
  const images = entry.user_answer_images ?? [];
  const paused = isPaused(entry);
  // "voided": the tutor withdrew the question, so there is nothing to review.
  const showReviewState =
    result !== "voided" &&
    (!!entry.practice?.is_mistake ||
      mistakesOnly ||
      result === "incorrect" ||
      result === "partial");
  const nextReview = entry.practice?.is_mistake && !paused ? entry.practice.due_at : null;
  const showsOwnAnswer =
    !hasOptions || images.length > 0 || (!!entry.user_answer && picked.length === 0);
  // An explanation often has no model answer; "—" under that title says nothing.
  const showsReference = hasOptions
    ? !!entry.correct_answer && known.length === 0
    : !!entry.correct_answer || entry.assessment_type !== "qualitative";
  const hasConversationSession =
    !!entry.session_id &&
    !entry.session_id.startsWith("reading-notebook:") &&
    !entry.session_id.startsWith("partner-notebook:");
  const independentProvenance =
    !hasConversationSession &&
    entry.source !== "book" &&
    entry.source !== "immersive_reading" &&
    entry.source !== "mastery_path"
      ? entry.material_title ||
        entry.section_title ||
        (entry.source === "partner_chat" ? entry.session_title : "") ||
        entry.origin_ref ||
        ""
      : "";

  return (
    <li
      data-anim="fold"
      className={`group rounded-xl border bg-[var(--card)] px-4 py-3.5 transition-all [&_.md-renderer>:last-child]:mb-0 ${
        selected
          ? "border-[var(--primary)]/50 shadow-sm ring-1 ring-[var(--primary)]/20"
          : "border-[var(--border)] hover:border-[var(--border)] hover:shadow-sm"
      } ${disabled ? "pointer-events-none opacity-50" : ""}`}
    >
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          checked={selected}
          onChange={onToggleSelected}
          aria-label={t("Select")}
          className={`mt-1 h-3.5 w-3.5 shrink-0 cursor-pointer accent-[var(--primary)] transition-opacity ${
            selected ? "opacity-100" : "opacity-70 hover:opacity-100"
          }`}
        />

        <div className="min-w-0 flex-1">
          <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
            <span
              className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${badge.className}`}
            >
              {t(badge.label)}
            </span>
            {entry.difficulty && (
              <span
                className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                  entry.difficulty === "hard"
                    ? "bg-red-50 text-red-600 dark:bg-red-950/30 dark:text-red-400"
                    : entry.difficulty === "medium"
                      ? "bg-amber-50 text-amber-600 dark:bg-amber-950/30 dark:text-amber-400"
                      : "bg-green-50 text-green-600 dark:bg-green-950/30 dark:text-green-400"
                }`}
              >
                {t(DIFFICULTY_LABEL_KEYS[entry.difficulty] ?? entry.difficulty)}
              </span>
            )}
            {entry.question_type && (
              <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
                {t(QUESTION_TYPE_LABELS[entry.question_type] || entry.question_type)}
              </span>
            )}
            <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
              {t(ASSESSMENT_SOURCE_LABELS[entry.source] || "Unknown Source")}
            </span>
            {entry.assessment_type && ASSESSMENT_TYPE_LABELS[entry.assessment_type] ? (
              <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
                {t(ASSESSMENT_TYPE_LABELS[entry.assessment_type])}
              </span>
            ) : null}
            {entry.score_trend && (
              <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
                {t(TREND_LABELS[entry.score_trend] || "First Attempt")}
              </span>
            )}
            {showReviewState && (paused || !entry.is_correct) && (
              <span
                className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                  paused
                    ? "bg-green-100 text-green-700 dark:bg-green-950/30 dark:text-green-400"
                    : "bg-amber-100 text-amber-700 dark:bg-amber-950/30 dark:text-amber-400"
                }`}
              >
                {paused ? t("Resolved") : t("Needs Review")}
              </span>
            )}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          <CategoryMenu
            categories={categories}
            activeIds={filed.map(category => category.id)}
            disabled={disabled}
            onPick={onFile}
            onUnpick={onUnfile}
            onCreate={onCreateAndFile}
          />
          <Tooltip label={entry.bookmarked ? t("Remove Bookmark") : t("Bookmark")}>
            <button
              type="button"
              onClick={onToggleBookmark}
              disabled={disabled}
              aria-label={entry.bookmarked ? t("Remove Bookmark") : t("Bookmark")}
              className={`rounded-lg p-1.5 transition-colors disabled:opacity-40 ${
                entry.bookmarked
                  ? "text-[var(--primary)]"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
              }`}
            >
              <Bookmark className="h-3.5 w-3.5" fill={entry.bookmarked ? "currentColor" : "none"} />
            </button>
          </Tooltip>
          {showReviewState && (
            <Tooltip label={paused ? t("Reopen Review") : t("Mark Resolved")}>
              <button
                type="button"
                onClick={onToggleResolved}
                disabled={disabled}
                aria-label={paused ? t("Reopen Review") : t("Mark Resolved")}
                className={`rounded-lg p-1.5 transition-colors disabled:opacity-40 ${
                  paused
                    ? "text-green-600 dark:text-green-400"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]"
                }`}
              >
                {paused ? (
                  <RotateCcw className="h-3.5 w-3.5" />
                ) : (
                  <CheckCheck className="h-3.5 w-3.5" />
                )}
              </button>
            </Tooltip>
          )}
          <Tooltip label={t("Delete")}>
            <button
              type="button"
              onClick={onDelete}
              disabled={disabled}
              aria-label={t("Delete")}
              className="rounded-lg p-1.5 text-[var(--muted-foreground)] transition-colors hover:bg-red-50 hover:text-red-500 disabled:opacity-40 dark:hover:bg-red-950/30"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </Tooltip>
        </div>
      </div>

      <div
        className="mt-3 min-w-0 text-[14px] text-foreground sm:pl-[1.625rem]"
        data-testid="question-stem"
      >
        <MarkdownRenderer
          content={practiceMarkdown(entry.question)}
          variant="prose"
          className="text-[14px] leading-relaxed [overflow-wrap:anywhere] [&_pre]:max-w-full [&_pre]:overflow-x-auto"
          allowHtml={false}
        />
      </div>

      {/* Aligned with the question text: checkbox (0.875rem) + gap (0.75rem). */}
      <div className="mt-3 space-y-2" style={{ paddingLeft: "1.625rem" }}>
        {hasOptions && (
          <div className="space-y-1">
            {Object.entries(options).map(([key, text]) => {
              const mark = answersVisible ? optionMark(entry, key) : null;
              const isCorrectAnswer = !!mark?.right;
              const isWrongPick = !!mark?.wrong;
              return (
                <div
                  key={key}
                  className={`flex items-start gap-2.5 rounded-lg border px-3 py-1.5 text-[13px] ${
                    isCorrectAnswer
                      ? "border-green-200 bg-green-50/60 dark:border-green-900 dark:bg-green-950/20"
                      : isWrongPick
                        ? "border-red-200 bg-red-50/60 dark:border-red-900 dark:bg-red-950/20"
                        : "border-transparent bg-[var(--muted)]/30"
                  }`}
                >
                  <span
                    className={`mt-px shrink-0 font-semibold ${
                      isCorrectAnswer
                        ? "text-green-600 dark:text-green-400"
                        : isWrongPick
                          ? "text-red-600 dark:text-red-400"
                          : "text-[var(--muted-foreground)]"
                    }`}
                  >
                    {key}.
                  </span>
                  <div
                    className={`min-w-0 flex-1 [overflow-wrap:anywhere] ${
                      isCorrectAnswer || isWrongPick
                        ? "text-[var(--foreground)]"
                        : "text-[var(--muted-foreground)]"
                    }`}
                  >
                    <MarkdownRenderer
                      content={practiceMarkdown(practiceOptionText(entry.question_type, text, t))}
                      variant="compact"
                      className="font-sans text-[13px] [&_p:first-child]:mt-0 [&_p:last-child]:mb-0 [&_p]:my-0"
                      allowHtml={false}
                    />
                  </div>
                  {isCorrectAnswer && (
                    <span className="mt-px shrink-0 text-[10px] font-medium text-green-600 dark:text-green-400">
                      ✓ {t("Correct")}
                    </span>
                  )}
                  {mark?.picked && (
                    <span
                      className={`mt-px shrink-0 text-[10px] font-medium ${
                        isWrongPick
                          ? "text-red-600 dark:text-red-400"
                          : isCorrectAnswer
                            ? "text-green-600 dark:text-green-400"
                            : "text-[var(--muted-foreground)]"
                      }`}
                    >
                      {isWrongPick ? "✗ " : ""}
                      {t("Your pick")}
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        )}
        <details
          open={collapseAnswers ? undefined : true}
          onToggle={event => setAnswersVisible(event.currentTarget.open)}
          className="space-y-2"
        >
          <summary className="cursor-pointer py-1 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)]">
            {t("Answer and explanation")}
          </summary>

          {/* The marks on the options say it all, unless an answer names none of
              them or was photographed. */}
          {(showsOwnAnswer || showsReference) && (
            <div
              className={`grid gap-2 ${showsOwnAnswer && showsReference ? "sm:grid-cols-2" : ""}`}
            >
              {showsOwnAnswer && (
                <AnswerBlock
                  label={`${t("Your Answer")}${
                    result === "correct" ? " ✓" : result === "incorrect" ? " ✗" : ""
                  }`}
                  body={picked.length ? "" : practiceAnswer(entry, entry.user_answer, [], t)}
                  images={images}
                  tone={
                    result === "correct" ? "correct" : result === "incorrect" ? "wrong" : "neutral"
                  }
                  questionType={entry.question_type}
                />
              )}
              {showsReference && (
                <AnswerBlock
                  label={t("Reference Answer")}
                  body={practiceAnswer(entry, entry.correct_answer, [], t)}
                  tone="correct"
                  questionType={entry.question_type}
                />
              )}
            </div>
          )}

          {entry.ai_judgment && (
            <AnswerBlock
              label={t("AI Judgment")}
              body={entry.ai_judgment}
              tone="neutral"
            />
          )}

          {entry.explanation && (
            <div className="rounded-lg border border-blue-200/60 bg-blue-50/30 px-3 py-2 dark:border-blue-900/40 dark:bg-blue-950/15">
              <div className="mb-1 text-[10.5px] font-medium uppercase tracking-wide text-blue-600 dark:text-blue-400">
                {entry.assessment_type === "qualitative" ? t("Tutor's comment") : t("Explanation")}
              </div>
              <div className="text-[13px] leading-relaxed text-[var(--foreground)]">
                <MarkdownRenderer
                  content={entry.explanation}
                  variant="prose"
                  className="text-[13px] leading-relaxed"
                  enableMath
                />
              </div>
            </div>
          )}

          {!!entry.practice?.review_count && (
            <AnswerBlock
              label={t("Latest practice answer")}
              body={
                practiceAnswer(
                  entry,
                  entry.practice.last_answer || "",
                  (entry.practice.last_answer || "").split(","),
                  t,
                ) || t("No answer recorded.")
              }
              tone={entry.practice.last_rating === "again" ? "wrong" : "neutral"}
              questionType={entry.practice.last_answer ? entry.question_type : undefined}
            />
          )}
        </details>
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px]">
          <div className="flex flex-wrap items-center gap-1.5">
            {filed.map(category => (
              <span
                key={category.id}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--muted)]/40 py-0.5 pl-2 pr-1 text-[var(--muted-foreground)]"
              >
                {category.name}
                <Tooltip label={t("Remove tag")}>
                  <button
                    type="button"
                    onClick={() => void onUnfile(category.id)}
                    disabled={disabled}
                    aria-label={t("Remove tag")}
                    className="rounded p-0.5 transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
                  >
                    <X className="h-2.5 w-2.5" />
                  </button>
                </Tooltip>
              </span>
            ))}
            {hasConversationSession && entry.source !== "import" && (
              <Link
                href={
                  entry.source === "mastery_path" && (entry.mastery_path_id || entry.material_id)
                    ? masterySessionRoute(
                        entry.mastery_path_id || entry.material_id,
                        entry.session_id
                      )
                    : `/chat/${encodeURIComponent(entry.session_id)}`
                }
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <ExternalLink size={10} />
                {entry.session_title || t("Original Session")}
              </Link>
            )}
            {independentProvenance && (
              <span className="inline-flex items-center rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)]">
                {independentProvenance}
              </span>
            )}
            {entry.source === "book" && entry.material_id && (
              <Link
                href={bookRoute(entry.material_id, entry.section_id)}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <ExternalLink size={10} />
                {entry.section_title || entry.material_title || t("Material")}
              </Link>
            )}
            {entry.source === "mastery_path" && entry.material_title && (
              <span className="inline-flex items-center rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)]">
                {entry.material_title}
                {entry.section_title ? ` · ${entry.section_title}` : ""}
              </span>
            )}
            {entry.source === "immersive_reading" &&
              (entry.material_title || entry.section_title || entry.material_id) && (
                <span className="inline-flex items-center rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)]">
                  {entry.section_title || entry.material_title || entry.material_id}
                </span>
              )}
            {entry.followup_session_id && (
              <Link
                href={`/chat/${encodeURIComponent(entry.followup_session_id)}`}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--muted)]/40 px-2 py-0.5 text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <MessageSquare size={10} />
                {t("Follow-up")}
              </Link>
            )}
          </div>
          {nextReview !== null && (
            <span className="text-[var(--muted-foreground)]">
              {nextReview * 1000 <= now
                ? t("Due now")
                : t("Next review: {{date}}", {
                    date: new Date(nextReview * 1000).toLocaleDateString(interfaceLocale()),
                  })}
            </span>
          )}
          <span className="text-[var(--muted-foreground)]">
            {new Date(entry.created_at * 1000).toLocaleString(interfaceLocale())}
          </span>
        </div>
      </div>
    </li>
  );
}
