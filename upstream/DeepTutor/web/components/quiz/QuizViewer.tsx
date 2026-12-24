"use client";

import {
  type ChangeEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Bookmark,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Eye,
  ImagePlus,
  Loader2,
  MessageSquarePlus,
  RotateCcw,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import MarkdownRenderer from "@/components/common/MarkdownRenderer";
import {
  useAllFollowupThreads,
  useQuizFollowupController,
} from "@/context/QuizFollowupContext";
import {
  isConceptQuizQuestion,
  isFillInBlankQuizQuestion,
  resolveChoiceAnswerKey,
  resolveConceptAnswer,
} from "@/lib/quiz-question-type";
import {
  VERDICT_BADGES,
  entryVerdict,
  isMultipleChoice,
  judgedVerdict,
  needsJudging,
  ownVerdict,
  type QuizVerdict,
} from "@/lib/quiz-verdict";
import {
  readFileAsBase64,
  startQuizJudge,
  type QuizJudgeHandle,
} from "@/lib/quiz-judge";
import { attachmentRejectionText } from "@/features/chat/controllers/pending-attachments";
import { classifyFile, unsupportedFileText } from "@/lib/doc-attachments";
import { calmActionError } from "@/lib/learner-copy";
import { notify } from "@/lib/notifications";
import {
  DIFFICULTY_LABEL_KEYS,
  QUIZ_TYPE_LABEL_KEYS,
  type QuizQuestion,
} from "@/lib/quiz-types";
import CategoryMenu from "@/components/space/question-bank/CategoryMenu";
import {
  addEntryToCategory,
  createCategory,
  listCategories,
  lookupNotebookEntry,
  updateNotebookEntry,
  upsertNotebookEntry,
  type NotebookCategory,
} from "@/lib/notebook-api";
import { recordQuizResults } from "@/lib/session-api";
import { apiUrl } from "@/lib/api";
import Tooltip from "@/shared/ui/Tooltip";

import { randomUuid } from "@/lib/random-uuid";
import { openWorkspaceDraft } from "@/lib/workspace-drafts";
import { activeWorkspaceId } from "@/lib/workspace-scope";

/** The server writes these in lower-case English; the learner reads the
 *  words of the settings panel. */
/** Resolve a possibly-relative AttachmentStore URL to an absolute one so
 *  ``<img src>`` works regardless of the API/frontend port pairing. */
function resolveImageSrc(url: string | null | undefined): string | undefined {
  if (!url) return undefined;
  if (/^(https?:|data:|blob:)/i.test(url)) return url;
  return apiUrl(url);
}

interface QuizViewerProps {
  questions: QuizQuestion[];
  sessionId?: string | null;
  /**
   * The ``turn_id`` of the assistant turn that produced this quiz. Scopes
   * notebook lookups/upserts so two quizzes generated in the same chat
   * session don't share answer state — positional question ids
   * (``q_1``..``q_N``) repeat across quizzes (issues #487 / #677). When
   * absent (only legacy turns persisted before turn ids existed), the card
   * is local-only: answers grade client-side but the notebook is never
   * read or written, so state can't leak across quizzes.
   */
  turnId?: string | null;
  language?: string;
}

type AnswerImage = {
  /**
   * Local-only identifier used to key React lists and to remove a
   * specific image. When the image has been persisted server-side the
   * field is replaced with the stable AttachmentStore id.
   */
  id: string;
  /** Base64 (no ``data:`` prefix) when freshly picked client-side. */
  base64: string | null;
  /** AttachmentStore URL once the upsert response confirms persistence. */
  url: string | null;
  filename: string;
  mime: string;
  /** Blob: URL for the local <img> preview when ``base64`` is present. */
  previewUrl: string | null;
};

type AnswerState = {
  selected: string | null;
  typed: string;
  submitted: boolean;
  images: AnswerImage[];
  /** Said by the learner or the AI judge; the page cannot judge free text. */
  verdict: QuizVerdict | null;
};

const EMPTY_ANSWER: AnswerState = {
  selected: null,
  typed: "",
  submitted: false,
  images: [],
  verdict: null,
};

function makeAnswerImageId(): string {
  return randomUuid().replaceAll("-", "").slice(0, 12);
}

type JudgmentState = {
  text: string;
  isStreaming: boolean;
  error: string | null;
};

const EMPTY_JUDGMENT: JudgmentState = {
  text: "",
  isStreaming: false,
  error: null,
};

type AnswerView = "reference" | "judgment";
type SaveState = "saving" | "saved" | "pending" | "failed";

function getQuestionKey(question: QuizQuestion, index: number): string {
  return question.question_id || `question_${index + 1}`;
}

function getUserAnswer(question: QuizQuestion, answer: AnswerState): string {
  // Choice + concept use the ``selected`` field (option key / "true" / "false").
  if (
    isMultipleChoice(question) ||
    isConceptQuizQuestion(question.question_type)
  ) {
    return answer.selected ?? "";
  }
  // Fill-in-blank + free-text types use the typed string.
  return answer.typed.trim();
}

function verdictOf(question: QuizQuestion, answer: AnswerState): QuizVerdict {
  const own = ownVerdict(question, getUserAnswer(question, answer));
  return needsJudging(question) ? (answer.verdict ?? own) : own;
}

export default function QuizViewer(props: QuizViewerProps) {
  const workspaceId = activeWorkspaceId();
  // Question ids start again on each branch. Never carry answers or a retry
  // across a change of workspace, conversation or generating turn.
  const key = JSON.stringify([workspaceId, props.sessionId, props.turnId]);
  return <TurnQuiz key={key} {...props} workspaceId={workspaceId} />;
}

function TurnQuiz({
  questions,
  sessionId,
  turnId,
  workspaceId,
  language = "en",
}: QuizViewerProps & { workspaceId: string }) {
  const { t } = useTranslation();
  const followupController = useQuizFollowupController();
  // Read all follow-up threads so we can light up the "N messages" badge
  // and the per-chip dot indicator. Owned by QuizFollowupProvider so
  // QuizFollowupTabBody and QuizViewer stay in sync.
  const followupThreads = useAllFollowupThreads();
  const [idx, setIdx] = useState(0);
  const [answers, setAnswers] = useState<Record<number, AnswerState>>({});
  const lastReportedSignatureRef = useRef("");
  const [saveStates, setSaveStates] = useState<Record<string, SaveState>>({});
  const [draftsReady, setDraftsReady] = useState(!sessionId || !turnId);
  const savingRef = useRef(new Set<string>());
  const queuedRef = useRef(new Map<string, AnswerState>());
  const upsertRef = useRef<
    (question: QuizQuestion, answer: AnswerState, index: number) => Promise<void>
  >(async () => undefined);
  const editedRef = useRef(new Set<number>());
  const draftStoresRef = useRef(new Map<string, ReturnType<typeof openWorkspaceDraft>>());
  const draftTextsRef = useRef(new Map<string, string>());
  const [reportFailed, setReportFailed] = useState(false);
  const [reportRetry, setReportRetry] = useState(0);
  const getDraftStore = useCallback((key: string | null) => {
    const scope = `${encodeURIComponent(sessionId || "")}/${encodeURIComponent(turnId || "")}`;
    const path = key === null
      ? `/quiz-report-pending/${scope}`
      : `/quiz-pending/${scope}/${encodeURIComponent(key)}`;
    const identity = `${workspaceId}:${path}`;
    let store = draftStoresRef.current.get(identity);
    if (!store) {
      store = openWorkspaceDraft(workspaceId, path).catch((error) => {
        draftStoresRef.current.delete(identity);
        throw error;
      });
      draftStoresRef.current.set(identity, store);
    }
    return store;
  }, [sessionId, turnId, workspaceId]);

  useEffect(() => {
    if (!sessionId || !turnId) return;
    let cancelled = false;
    setDraftsReady(false);
    void Promise.all(questions.map(async (question, index) => {
      const key = getQuestionKey(question, index);
      try {
        const draft = await (await getDraftStore(key)).read();
        if (!draft || cancelled || editedRef.current.has(index)) return;
        const pending = JSON.parse(draft.text);
        if (pending.question !== JSON.stringify(question) || !pending.answer?.submitted || !Array.isArray(pending.answer.images)) return;
        draftTextsRef.current.set(key, draft.text);
        editedRef.current.add(index);
        setAnswers((prev) => ({ ...prev, [index]: pending.answer }));
        setSaveStates((prev) => ({ ...prev, [key]: "pending" }));
      } catch {
        // Submission retries storage and explicitly reports any failure.
      }
    })).finally(() => { if (!cancelled) setDraftsReady(true); });
    return () => { cancelled = true; };
  }, [sessionId, turnId, questions, getDraftStore]);

  const [entryIds, setEntryIds] = useState<Record<string, number>>({});
  const [bookmarked, setBookmarked] = useState<Record<string, boolean>>({});
  // Captured from the notebook entry on lookup so QuizFollowupTabBody
  // can hydrate prior chat history when the follow-up tab opens.
  const [followupSessionIds, setFollowupSessionIds] = useState<
    Record<string, string>
  >({});
  const [categories, setCategories] = useState<NotebookCategory[]>([]);

  const [judgments, setJudgments] = useState<Record<number, JudgmentState>>({});
  const [answerViews, setAnswerViews] = useState<Record<number, AnswerView>>(
    {},
  );
  // Per-question collapsed state for the Reference / Judgment review
  // block. Default: expanded. Persists per question while the QuizViewer
  // instance is alive.
  const [reviewCollapsed, setReviewCollapsed] = useState<
    Record<number, boolean>
  >({});
  const judgeHandlesRef = useRef<Map<number, QuizJudgeHandle>>(new Map());
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(
    () => () => {
      judgeHandlesRef.current.forEach((handle) => handle.close());
      judgeHandlesRef.current.clear();
    },
    [],
  );

  const q = questions[idx];
  const ans = answers[idx] ?? EMPTY_ANSWER;
  const total = questions.length;
  const navigationProgress = total > 0 ? ((idx + 1) / total) * 100 : 0;
  const questionKey = q ? getQuestionKey(q, idx) : "";
  const completedCount = useMemo(
    () => Object.values(answers).filter((answer) => answer.submitted).length,
    [answers],
  );

  const updateAnswer = useCallback(
    (patch: Partial<AnswerState>) => {
      editedRef.current.add(idx);
      setAnswers((prev) => ({
        ...prev,
        [idx]: { ...(prev[idx] ?? EMPTY_ANSWER), ...patch },
      }));
    },
    [idx],
  );

  // ── Notebook integration ──────────────────────────────────────

  const refreshEntryId = useCallback(
    async (qKey: string, sId: string, questionIndex?: number) => {
      // No turn identity → no notebook reads. A turn-less lookup can only
      // resolve against another turn's rows (question ids are positional),
      // which is exactly the cross-quiz answer inheritance of #677.
      if (!turnId) return;
      try {
        const entry = await lookupNotebookEntry(sId, qKey, turnId);
        if (entry) {
          setEntryIds((prev) => ({ ...prev, [qKey]: entry.id }));
          setBookmarked((prev) => ({ ...prev, [qKey]: entry.bookmarked }));
          if (entry.followup_session_id) {
            setFollowupSessionIds((prev) => ({
              ...prev,
              [qKey]: entry.followup_session_id,
            }));
          }
          const persistedImages = (entry.user_answer_images ?? []).map(
            (image) => ({
              id: image.id || makeAnswerImageId(),
              base64: null,
              url: image.url || null,
              filename: image.filename || "answer.png",
              mime: image.mime_type || "image/png",
              previewUrl: null,
            }),
          );
          if (
            questionIndex !== undefined &&
            (entry.user_answer || persistedImages.length > 0)
          ) {
            setAnswers((prev) => {
              if (prev[questionIndex]?.submitted || editedRef.current.has(questionIndex)) return prev;
              return {
                ...prev,
                [questionIndex]: {
                  ...EMPTY_ANSWER,
                  selected: entry.user_answer || null,
                  typed: entry.user_answer || "",
                  images: persistedImages,
                  submitted: true,
                  verdict: entryVerdict(entry),
                },
              };
            });
          }
          // Rehydrate the AI judgment so the learner can keep reading
          // it across page refreshes. We only overwrite when local state
          // is still empty so an in-flight judge run isn't clobbered.
          if (
            questionIndex !== undefined &&
            entry.ai_judgment &&
            entry.ai_judgment.length > 0
          ) {
            setJudgments((prev) => {
              const current = prev[questionIndex];
              if (current?.text || current?.isStreaming) return prev;
              return {
                ...prev,
                [questionIndex]: {
                  text: entry.ai_judgment ?? "",
                  isStreaming: false,
                  error: null,
                },
              };
            });
          }
        }
      } catch {
        /* entry may not exist yet */
      }
    },
    [turnId],
  );

  useEffect(() => {
    if (!sessionId) return;
    questions.forEach((question, i) => {
      const key = getQuestionKey(question, i);
      void refreshEntryId(key, sessionId, i);
    });
  }, [sessionId, questions, refreshEntryId]);

  const handleToggleBookmark = useCallback(async () => {
    if (!q || !sessionId) return;
    const key = getQuestionKey(q, idx);
    const eId = entryIds[key];
    if (!eId) return;
    const next = !bookmarked[key];
    setBookmarked((prev) => ({ ...prev, [key]: next }));
    try {
      await updateNotebookEntry(eId, { bookmarked: next });
    } catch {
      setBookmarked((prev) => ({ ...prev, [key]: !next }));
    }
  }, [bookmarked, entryIds, idx, q, sessionId]);

  const loadCategories = useCallback(async () => {
    try {
      setCategories(await listCategories());
    } catch {
      /* ignore */
    }
  }, []);

  // Load the category list once, so the file-into menu opens already
  // populated. Guarded against a late response landing after unmount.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await listCategories();
        if (!cancelled) setCategories(next);
      } catch {
        /* ignore */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleAddToCategory = useCallback(
    async (catId: number) => {
      if (!q) return;
      const eId = entryIds[getQuestionKey(q, idx)];
      if (!eId) return;
      await addEntryToCategory(eId, catId);
      await loadCategories();
    },
    [entryIds, idx, loadCategories, q],
  );

  const handleCreateAndAdd = useCallback(
    async (name: string) => {
      if (!q) return;
      const eId = entryIds[getQuestionKey(q, idx)];
      if (!eId) return;
      const cat = await createCategory(name);
      await addEntryToCategory(eId, cat.id);
      await loadCategories();
    },
    [entryIds, idx, loadCategories, q],
  );

  const isChoice = q ? isMultipleChoice(q) : false;
  const isConcept = q ? isConceptQuizQuestion(q.question_type) : false;
  const isFillBlank = q ? isFillInBlankQuizQuestion(q.question_type) : false;
  // Fill-in-the-blank questions normally use exact text grading, but formulas
  // can be much easier to submit as a photo. Keep the existing image path for
  // open-ended questions and extend it to fill-in-the-blank questions only.
  const canAttachImage = q ? needsJudging(q) : false;
  const currentUserAnswer = q ? getUserAnswer(q, ans) : "";
  const verdict = q ? verdictOf(q, ans) : "ungraded";

  const submittedResults = useMemo(
    () =>
      questions.flatMap((question, questionIdx) => {
        const answer = answers[questionIdx];
        if (!answer?.submitted) return [];
        const result = verdictOf(question, answer);
        return [
          {
            question_id: question.question_id,
            question: question.question,
            question_type: question.question_type,
            options: question.options ?? {},
            user_answer: getUserAnswer(question, answer),
            correct_answer: question.correct_answer,
            explanation: question.explanation ?? "",
            difficulty: question.difficulty ?? "",
            is_correct: result === "correct",
            result,
          },
        ];
      }),
    [answers, questions],
  );

  useEffect(() => {
    // Reporting requires a turn identity: an empty ``turn_id`` write lands
    // in the shared legacy namespace, where the next quiz's identically
    // numbered questions would pick it up as their own answers (#677).
    if (!sessionId || !turnId || !draftsReady || total === 0 || completedCount !== total)
      return;
    const saves = Object.values(saveStates);
    if (saves.some((state) => state !== "saved")) return;
    // A verdict that comes later is saved with its question. It must not add
    // the whole quiz to the conversation once more.
    const signature = JSON.stringify(
      submittedResults.map((item) => [item.question_id, item.user_answer]),
    );
    if (!signature || signature === lastReportedSignatureRef.current) return;
    lastReportedSignatureRef.current = signature;
    setReportFailed(false);
    void (async () => {
      // Hydrating a completed quiz is a read. Only an interrupted report
      // needs sending again. The account-scoped draft holds no answer text.
      const pending = await getDraftStore(null);
      if (!saves.length && !(await pending.read())) return;
      if (lastReportedSignatureRef.current !== signature) return;
      const revision = randomUuid();
      await pending.save({ text: revision, attachments: [] });
      if (activeWorkspaceId() !== workspaceId) return;
      await recordQuizResults(sessionId, submittedResults, turnId);
      await pending.clearIf(revision);
      questions.forEach((question, i) => {
        void refreshEntryId(getQuestionKey(question, i), sessionId);
      });
    })().catch((error) => {
      console.error("Failed to record quiz results:", error);
      if (lastReportedSignatureRef.current === signature) setReportFailed(true);
    });
  }, [
    completedCount,
    draftsReady,
    getDraftStore,
    questions,
    refreshEntryId,
    sessionId,
    submittedResults,
    total,
    turnId,
    saveStates,
    reportRetry,
    workspaceId,
  ]);

  const upsertSingleQuestion = useCallback(
    async (
      question: QuizQuestion,
      answer: AnswerState,
      questionIndex: number,
    ) => {
      if (!sessionId || !turnId) return;
      const key = getQuestionKey(question, questionIndex);
      const result = verdictOf(question, answer);
      // One write per question at a time, including rapid double clicks. A
      // verdict given meanwhile is written afterwards.
      if (savingRef.current.has(key)) {
        queuedRef.current.set(key, answer);
        return;
      }
      savingRef.current.add(key);
      setSaveStates((prev) => ({ ...prev, [key]: "saving" }));
      let locallySaved = false;
      const text = JSON.stringify({
        revision: randomUuid(), question: JSON.stringify(question),
        answer: { ...answer, images: answer.images.map((image) => ({ ...image, previewUrl: null })) },
      });
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 30_000);
      try {
        const store = await getDraftStore(key);
        await store.save({ text, attachments: [] });
        locallySaved = true;
        draftTextsRef.current.set(key, text);
        const imagePayload = answer.images.map((image) => ({
          id: image.id,
          base64: image.base64 ?? undefined,
          url: image.url ?? undefined,
          filename: image.filename,
          mime_type: image.mime,
        }));
        const entry = await upsertNotebookEntry({
          session_id: sessionId,
          turn_id: turnId,
          question_id: question.question_id,
          question: question.question,
          question_type: question.question_type,
          options: question.options ?? {},
          correct_answer: question.correct_answer,
          explanation: question.explanation ?? "",
          difficulty: question.difficulty ?? "",
          user_answer: getUserAnswer(question, answer),
          user_answer_images: imagePayload,
          is_correct: result === "correct",
          result,
        }, { signal: controller.signal, workspaceId });
        await store.clearIf(text);
        draftTextsRef.current.delete(key);
        setSaveStates((prev) => ({ ...prev, [key]: "saved" }));
        setEntryIds((prev) => ({ ...prev, [key]: entry.id }));
        setBookmarked((prev) => ({ ...prev, [key]: entry.bookmarked }));
        // Replace freshly-uploaded ``base64`` images with the
        // AttachmentStore URLs the server hands back, so subsequent
        // upserts don't re-upload the same bytes and the previews can
        // survive a page reload by falling through to ``url``.
        const persisted = entry.user_answer_images ?? [];
        if (persisted.length > 0) {
          setAnswers((prev) => {
            const current = prev[questionIndex];
            if (!current) return prev;
            const byId = new Map(persisted.map((image) => [image.id, image]));
            const nextImages = current.images.map((image) => {
              const match = byId.get(image.id);
              if (!match) return image;
              return {
                ...image,
                url: match.url || image.url,
                // Drop base64 once the server has the bytes.
                base64: null,
              };
            });
            return {
              ...prev,
              [questionIndex]: { ...current, images: nextImages },
            };
          });
        }
      } catch {
        setSaveStates((prev) => ({ ...prev, [key]: locallySaved ? "pending" : "failed" }));
      } finally {
        clearTimeout(timer);
        savingRef.current.delete(key);
        const queued = queuedRef.current.get(key);
        queuedRef.current.delete(key);
        if (queued) void upsertRef.current(question, queued, questionIndex);
      }
    },
    [sessionId, turnId, getDraftStore, workspaceId],
  );
  useEffect(() => {
    upsertRef.current = upsertSingleQuestion;
  }, [upsertSingleQuestion]);

  /** What the learner or the AI judge says about answer ``questionIndex``. */
  const recordVerdict = useCallback(
    (questionIndex: number, answer: AnswerState, next: QuizVerdict) => {
      const question = questions[questionIndex];
      if (!question || !needsJudging(question)) return;
      const judged = { ...answer, verdict: next };
      setAnswers((prev) => ({ ...prev, [questionIndex]: judged }));
      void upsertRef.current(question, judged, questionIndex);
    },
    [questions],
  );

  const handleSubmit = () => {
    if (ans.submitted || !q || !draftsReady) return;
    const newAnswer = { ...(answers[idx] ?? EMPTY_ANSWER), submitted: true };
    updateAnswer({ submitted: true });
    void upsertSingleQuestion(q, newAnswer, idx);
  };

  const handleReset = () => {
    if (savingRef.current.has(questionKey)) return;
    const pending = draftTextsRef.current.get(questionKey);
    if (pending) {
      void getDraftStore(questionKey).then((store) => store.clearIf(pending)).catch(() => {});
      draftTextsRef.current.delete(questionKey);
    }
    setSaveStates((prev) => { const next = { ...prev }; delete next[questionKey]; return next; });
    // Reset typed/selected state but keep an attached image so the learner
    // doesn't have to re-upload it when retrying.
    updateAnswer({ selected: null, typed: "", submitted: false, verdict: null });
    setJudgments((prev) => {
      const next = { ...prev };
      delete next[idx];
      return next;
    });
    setAnswerViews((prev) => {
      const next = { ...prev };
      delete next[idx];
      return next;
    });
    const existing = judgeHandlesRef.current.get(idx);
    if (existing) {
      existing.close();
      judgeHandlesRef.current.delete(idx);
    }
  };

  const handlePickImageClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleImageChange = useCallback(
    async (event: ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? []);
      // Reset the input so re-selecting the same file fires onChange again.
      event.target.value = "";
      if (files.length === 0) return;

      const newImages: AnswerImage[] = [];
      for (const file of files) {
        if (classifyFile(file) !== "image") {
          notify(t(unsupportedFileText(file), { name: file.name }), { tone: "error" });
          continue;
        }
        try {
          const { base64, mime, name } = await readFileAsBase64(file);
          newImages.push({
            id: makeAnswerImageId(),
            base64,
            url: null,
            filename: name,
            mime,
            previewUrl: URL.createObjectURL(file),
          });
        } catch {
          const { name, type } = file;
          notify(attachmentRejectionText([{ name, type, reason: "unreadable" }], t), {
            tone: "error",
          });
        }
      }
      if (newImages.length === 0) return;

      const prev = answers[idx] ?? EMPTY_ANSWER;
      updateAnswer({ images: [...prev.images, ...newImages] });
    },
    [answers, idx, t, updateAnswer],
  );

  const handleRemoveImage = useCallback(
    (imageId: string) => {
      const prev = answers[idx] ?? EMPTY_ANSWER;
      const remaining: AnswerImage[] = [];
      for (const image of prev.images) {
        if (image.id === imageId) {
          if (image.previewUrl) {
            try {
              URL.revokeObjectURL(image.previewUrl);
            } catch {
              /* ignore */
            }
          }
          continue;
        }
        remaining.push(image);
      }
      updateAnswer({ images: remaining });
    },
    [answers, idx, updateAnswer],
  );

  const handleAiJudge = useCallback(() => {
    if (!q) return;
    const answer = answers[idx] ?? EMPTY_ANSWER;
    const userAnswer = getUserAnswer(q, answer);
    if (!userAnswer && answer.images.length === 0) return;

    // Cancel any in-flight judge for this question before starting a new run.
    const existing = judgeHandlesRef.current.get(idx);
    if (existing) {
      existing.close();
      judgeHandlesRef.current.delete(idx);
    }

    setJudgments((prev) => ({
      ...prev,
      [idx]: { text: "", isStreaming: true, error: null },
    }));
    setAnswerViews((prev) => ({ ...prev, [idx]: "judgment" }));

    // Pass the UI language through; the backend falls back to English for
    // any language it has no judge prompt for. Collapsing to "en" here
    // meant a Ukrainian quiz was always graded in English.
    const judgeLanguage = language;

    const handle = startQuizJudge(
      {
        question: q.question,
        question_type: q.question_type ?? "",
        options: q.options ?? null,
        correct_answer: q.correct_answer ?? "",
        explanation: q.explanation ?? "",
        user_answer: userAnswer,
        user_answer_images: answer.images.map((image) => ({
          base64: image.base64,
          url: image.url,
          filename: image.filename,
          mime_type: image.mime,
        })),
        language: judgeLanguage,
        session_id: sessionId ?? null,
      },
      {
        onStart: () => {
          setJudgments((prev) => ({
            ...prev,
            [idx]: { text: "", isStreaming: true, error: null },
          }));
        },
        onChunk: (chunk) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: { ...current, text: current.text + chunk },
            };
          });
        },
        onDone: (finalText, whole) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: {
                ...current,
                text: finalText || current.text,
                isStreaming: false,
              },
            };
          });
          judgeHandlesRef.current.delete(idx);
          // Persist the AI judgment text on the notebook entry so it
          // survives a page refresh. Best-effort — a failed write just
          // means the next reload won't have the judgment cached.
          const key = q ? getQuestionKey(q, idx) : "";
          const eId = key ? entryIds[key] : undefined;
          if (eId && finalText.trim().length > 0) {
            void updateNotebookEntry(eId, { ai_judgment: finalText }).catch(
              () => {},
            );
          }
          const judged = whole ? judgedVerdict(finalText) : null;
          if (judged) recordVerdict(idx, answer, judged);
        },
        onError: (message) => {
          setJudgments((prev) => {
            const current = prev[idx] ?? EMPTY_JUDGMENT;
            return {
              ...prev,
              [idx]: { ...current, isStreaming: false, error: message },
            };
          });
          judgeHandlesRef.current.delete(idx);
        },
      },
    );
    judgeHandlesRef.current.set(idx, handle);
  }, [answers, entryIds, idx, language, q, recordVerdict, sessionId]);

  const handleStopAiJudge = useCallback(() => {
    judgeHandlesRef.current.get(idx)?.cancel();
    judgeHandlesRef.current.delete(idx);
  }, [idx]);

  const handleToggleAnswerView = useCallback(
    (view: AnswerView) => {
      setAnswerViews((prev) => ({ ...prev, [idx]: view }));
    },
    [idx],
  );

  // ── Follow-up (right-side viewer tab) ─────────────────────────
  //
  // Clicking "Follow-up" no longer expands an in-place panel — it opens
  // a dedicated tab in the SessionViewerPanel on the right, where a
  // chat-page-style UI runs the full ``chat`` capability against a
  // session that pins this question + answer + judgment as fixed
  // context. State for that chat lives in ``QuizFollowupProvider`` so
  // it survives tab toggles and is also reflected in this card's
  // message-count badge.

  const handleOpenFollowup = useCallback(() => {
    if (!q) return;
    const key = getQuestionKey(q, idx);
    const answer = answers[idx] ?? EMPTY_ANSWER;
    const judgment = judgments[idx] ?? EMPTY_JUDGMENT;
    followupController.openFollowupTab({
      questionKey: key,
      question: q,
      userAnswer: getUserAnswer(q, answer),
      verdict: verdictOf(q, answer),
      answerImages: answer.images.map((image) => ({
        id: image.id,
        base64: image.base64,
        url: image.url,
        filename: image.filename,
        mime: image.mime,
        previewUrl: image.previewUrl,
      })),
      aiJudgment: judgment.text,
      parentQuizSessionId: sessionId ?? null,
      notebookEntryId: entryIds[key] ?? null,
      followupSessionId: followupSessionIds[key] ?? null,
      language,
      tabLabel: `Q${idx + 1} · ${t("Follow-up")}`,
    });
  }, [
    answers,
    entryIds,
    followupController,
    followupSessionIds,
    idx,
    judgments,
    language,
    q,
    sessionId,
    t,
  ]);

  if (!q) return null;

  const currentEntryId = entryIds[questionKey];
  const currentBookmarked = bookmarked[questionKey] ?? false;

  return (
    <div
      data-chat-grow="quiz"
      className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)]"
    >
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2">
        <Tooltip label={t("Previous")}>
          <button
            type="button"
            onClick={() => setIdx((value) => Math.max(0, value - 1))}
            disabled={idx === 0}
            aria-label={t("Previous")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--muted)]/60 text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--primary)] hover:bg-[var(--primary)]/10 hover:text-[var(--primary)] disabled:cursor-not-allowed disabled:border-[var(--border)] disabled:bg-transparent disabled:text-[var(--muted-foreground)] disabled:opacity-40 disabled:hover:bg-transparent"
          >
            <ChevronLeft size={18} strokeWidth={2.5} />
          </button>
        </Tooltip>
        <span className="text-[11px] font-semibold text-[var(--muted-foreground)]">
          {completedCount}/{total}
        </span>
        <div className="flex flex-1 flex-wrap gap-1">
          {questions.map((question, questionIndex) => {
            const answer = answers[questionIndex];
            const isCurrent = questionIndex === idx;
            const done = answer?.submitted;
            const hasThread =
              Boolean(
                followupThreads[getQuestionKey(question, questionIndex)]
                  ?.sessionId,
              ) ||
              Boolean(
                followupThreads[getQuestionKey(question, questionIndex)]
                  ?.messages.length,
              );
            // Red and green only for a verdict; an answer nobody has judged
            // keeps the neutral "completed" tint.
            const correctness = done && answer ? verdictOf(question, answer) : null;
            const baseChip =
              "flex h-6 w-6 items-center justify-center rounded-full text-[10px] font-semibold transition-all";
            const chipClass = isCurrent
              ? `${baseChip} bg-[var(--primary)] text-white shadow-sm`
              : correctness === "correct"
                ? `${baseChip} bg-green-100 text-green-700 hover:bg-green-200 dark:bg-green-900/40 dark:text-green-300`
                : correctness === "incorrect"
                  ? `${baseChip} bg-red-100 text-red-700 hover:bg-red-200 dark:bg-red-900/40 dark:text-red-300`
                  : correctness === "partial"
                    ? `${baseChip} bg-amber-100 text-amber-700 hover:bg-amber-200 dark:bg-amber-900/40 dark:text-amber-300`
                  : done
                    ? `${baseChip} bg-[var(--primary)]/15 text-[var(--primary)]`
                    : `${baseChip} bg-[var(--muted)] text-[var(--muted-foreground)] hover:bg-[var(--border)]`;
            return (
              <button
                key={question.question_id || questionIndex}
                onClick={() => setIdx(questionIndex)}
                className={chipClass}
              >
                {/* Always the number: a lone check mark could not be told
                    from its neighbours. The colour says how it went. */}
                {hasThread && done && !isCurrent ? (
                  <span className="relative inline-flex">
                    {questionIndex + 1}
                    <span className="absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full bg-[var(--primary)]" />
                  </span>
                ) : (
                  questionIndex + 1
                )}
              </button>
            );
          })}
        </div>
        <Tooltip label={t("Next")}>
          <button
            type="button"
            onClick={() => setIdx((value) => Math.min(total - 1, value + 1))}
            disabled={idx === total - 1}
            aria-label={t("Next")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--muted)]/60 text-[var(--foreground)] shadow-sm transition-colors hover:border-[var(--primary)] hover:bg-[var(--primary)]/10 hover:text-[var(--primary)] disabled:cursor-not-allowed disabled:border-[var(--border)] disabled:bg-transparent disabled:text-[var(--muted-foreground)] disabled:opacity-40 disabled:hover:bg-transparent"
          >
            <ChevronRight size={18} strokeWidth={2.5} />
          </button>
        </Tooltip>
      </div>
      <div className="h-0.5 bg-[var(--muted)]">
        <div
          className="h-full bg-[var(--primary)] transition-all duration-300"
          style={{ width: `${navigationProgress}%` }}
        />
      </div>

      <div className="px-4 py-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium uppercase text-[var(--muted-foreground)]">
              Q{idx + 1}
            </span>
            {q.difficulty && (
              <span
                className={`rounded-md px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                  q.difficulty === "hard"
                    ? "bg-red-50 text-red-600 dark:bg-red-950/30 dark:text-red-400"
                    : q.difficulty === "medium"
                      ? "bg-amber-50 text-amber-600 dark:bg-amber-950/30 dark:text-amber-400"
                      : "bg-green-50 text-green-600 dark:bg-green-950/30 dark:text-green-400"
                }`}
              >
                {t(DIFFICULTY_LABEL_KEYS[q.difficulty] ?? q.difficulty)}
              </span>
            )}
            <span className="rounded-md bg-[var(--muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--muted-foreground)]">
              {t(QUIZ_TYPE_LABEL_KEYS[q.question_type] ?? q.question_type)}
            </span>
          </div>

          {ans.submitted && (
            <div className="relative flex items-center gap-1">
              <Tooltip label={currentBookmarked ? t("Remove Bookmark") : t("Bookmark")}>
                <button
                  type="button"
                  onClick={handleToggleBookmark}
                  disabled={!currentEntryId}
                  aria-label={currentBookmarked ? t("Remove Bookmark") : t("Bookmark")}
                  className={`rounded-lg p-1.5 transition-all disabled:opacity-30 ${
                    currentBookmarked
                      ? "scale-110 text-amber-500 dark:text-amber-400"
                      : "text-[var(--muted-foreground)] hover:text-amber-500 dark:hover:text-amber-400"
                  }`}
                >
                  <Bookmark
                    size={18}
                    strokeWidth={currentBookmarked ? 2.5 : 1.8}
                    fill={currentBookmarked ? "currentColor" : "none"}
                  />
                </button>
              </Tooltip>
              <CategoryMenu
                categories={categories}
                disabled={!currentEntryId}
                onPick={handleAddToCategory}
                onCreate={handleCreateAndAdd}
              />
              <Tooltip label={t("Follow-up Chat")}>
                <button
                  type="button"
                  onClick={handleOpenFollowup}
                  className="ml-1 inline-flex items-center gap-1 rounded-lg border border-[var(--primary)]/60 bg-[var(--primary)]/10 px-2 py-1 text-[12px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/15"
                >
                  <MessageSquarePlus size={13} />
                  {t("Follow-up")}
                  {(() => {
                    const tcount =
                      followupThreads[questionKey]?.messages.filter(
                        (m) => m.role !== "system",
                      ).length ?? 0;
                    return tcount > 0 ? (
                      <span className="rounded-full bg-[var(--primary)]/25 px-1.5 py-0 text-[10px]">
                        {tcount}
                      </span>
                    ) : null;
                  })()}
                </button>
              </Tooltip>
            </div>
          )}
        </div>

        <div className="mb-3 text-[14px] leading-relaxed">
          <MarkdownRenderer
            content={q.question}
            variant="prose"
            className="text-[var(--foreground)]"
            enableMath
          />
        </div>

        {isChoice ? (
          <div className="space-y-1.5">
            {Object.entries(q.options!).map(([key, text]) => {
              const isSelected = ans.selected === key;
              const correctKey = q.correct_answer
                .trim()
                .charAt(0)
                .toUpperCase();
              const isCorrectOption = key.toUpperCase() === correctKey;
              const showFeedback = ans.submitted;

              let optionClass =
                "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:border-[var(--primary)]/30 hover:bg-[var(--primary)]/[0.02]";

              if (isSelected && !showFeedback) {
                optionClass =
                  "border-[var(--primary)] bg-[var(--primary)]/[0.06] text-[var(--foreground)] ring-1 ring-[var(--primary)]/20";
              } else if (showFeedback && isCorrectOption) {
                optionClass =
                  "border-green-500 bg-green-50 text-green-800 dark:bg-green-950/20 dark:text-green-300 dark:border-green-700";
              } else if (showFeedback && isSelected && !isCorrectOption) {
                optionClass =
                  "border-red-400 bg-red-50 text-red-700 dark:bg-red-950/20 dark:text-red-300 dark:border-red-700";
              }

              return (
                <button
                  key={key}
                  disabled={ans.submitted}
                  onClick={() => updateAnswer({ selected: key })}
                  className={`flex w-full items-start gap-2.5 rounded-lg border px-3 py-2 text-left text-[13px] transition-all ${optionClass}`}
                >
                  <span
                    className={`mt-[1px] flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-bold ${
                      isSelected && !showFeedback
                        ? "border-[var(--primary)] bg-[var(--primary)] text-white"
                        : showFeedback && isCorrectOption
                          ? "border-green-500 bg-green-500 text-white"
                          : showFeedback && isSelected && !isCorrectOption
                            ? "border-red-400 bg-red-400 text-white"
                            : "border-[var(--border)] text-[var(--muted-foreground)]"
                    }`}
                  >
                    {showFeedback && isCorrectOption ? (
                      <Check size={11} />
                    ) : (
                      key
                    )}
                  </span>
                  <div className="min-w-0 leading-relaxed">
                    <MarkdownRenderer
                      content={text}
                      variant="compact"
                      enableMath
                    />
                  </div>
                </button>
              );
            })}
          </div>
        ) : isConcept ? (
          // Concept (true/false) — two large buttons.
          (() => {
            const correctTF = resolveConceptAnswer(q.correct_answer);
            const showFeedback = ans.submitted;
            const renderTFButton = (key: "true" | "false", label: string) => {
              const isSelected = ans.selected === key;
              const isCorrect = correctTF === key;
              let cls =
                "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] hover:border-[var(--primary)]/30";
              if (isSelected && !showFeedback) {
                cls =
                  "border-[var(--primary)] bg-[var(--primary)]/[0.08] text-[var(--foreground)] ring-1 ring-[var(--primary)]/25";
              } else if (showFeedback && isCorrect) {
                cls =
                  "border-green-500 bg-green-50 text-green-800 dark:bg-green-950/20 dark:text-green-300 dark:border-green-700";
              } else if (showFeedback && isSelected && !isCorrect) {
                cls =
                  "border-red-400 bg-red-50 text-red-700 dark:bg-red-950/20 dark:text-red-300 dark:border-red-700";
              }
              return (
                <button
                  key={key}
                  type="button"
                  disabled={ans.submitted}
                  onClick={() => updateAnswer({ selected: key })}
                  className={`flex flex-1 items-center justify-center gap-2 rounded-lg border px-3 py-3 text-[14px] font-semibold transition-all ${cls}`}
                >
                  {label}
                </button>
              );
            };
            return (
              <div className="flex gap-2">
                {renderTFButton("true", t("True"))}
                {renderTFButton("false", t("False"))}
              </div>
            );
          })()
        ) : isFillBlank ? (
          // Fill-in-the-blank — single-line input. The question text
          // already contains the literal ``____`` placeholder which the
          // learner sees in the rendered question above; this is just
          // where they type the missing word/phrase.
          <div>
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]/70">
              {t("Fill in the Blank")}
            </div>
            <input
              type="text"
              value={ans.typed}
              onChange={(event) => updateAnswer({ typed: event.target.value })}
              disabled={ans.submitted}
              placeholder={t("Type your answer...")}
              className={`w-full rounded-lg border px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--muted-foreground)] ${
                ans.submitted
                  ? "border-[var(--border)] bg-[var(--muted)] text-[var(--foreground)]"
                  : "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] focus:border-[var(--primary)]/40"
              }`}
            />
          </div>
        ) : (
          // Free-text branches: short_answer / written / coding.
          // Different default heights so essay-style "written" has more
          // room than a concept-style short answer.
          <div>
            <textarea
              value={ans.typed}
              onChange={(event) => updateAnswer({ typed: event.target.value })}
              disabled={ans.submitted}
              rows={
                q.question_type === "coding"
                  ? 6
                  : q.question_type === "written"
                    ? 5
                    : 3
              }
              placeholder={
                q.question_type === "coding"
                  ? t("Write your code here...")
                  : t("Type your answer...")
              }
              className={`w-full resize-y rounded-lg border px-3 py-2 text-[13px] outline-none transition-colors placeholder:text-[var(--muted-foreground)] ${
                ans.submitted
                  ? "border-[var(--border)] bg-[var(--muted)] text-[var(--foreground)]"
                  : "border-[var(--border)] bg-[var(--background)] text-[var(--foreground)] focus:border-[var(--primary)]/40"
              } ${q.question_type === "coding" ? "font-mono" : ""}`}
            />
          </div>
        )}

        {/* Image-as-answer attachment — offered for open-ended questions and
            fill-in-the-blank questions, where formulas may be cumbersome to
            type. Choice and concept questions keep their direct controls. */}
        {canAttachImage && (
          <div className="mt-2 space-y-2">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              multiple
              onChange={(event) => void handleImageChange(event)}
              className="hidden"
            />
            {ans.images.length > 0 && (
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
                {ans.images.map((image) => {
                  const previewSrc =
                    image.previewUrl ?? (image.base64 ? `data:${image.mime};base64,${image.base64}` : resolveImageSrc(image.url));
                  return (
                    <div
                      key={image.id}
                      className="group relative overflow-hidden rounded-md border border-[var(--border)] bg-[var(--background)]"
                    >
                      {previewSrc ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={previewSrc}
                          alt={image.filename}
                          className="h-24 w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-24 w-full items-center justify-center text-[10px] text-[var(--muted-foreground)]">
                          {image.filename}
                        </div>
                      )}
                      <div className="absolute inset-x-0 bottom-0 truncate bg-black/45 px-1.5 py-0.5 text-[10px] text-white">
                        {image.filename}
                      </div>
                      {!ans.submitted && (
                        <span className="absolute right-1 top-1 opacity-0 transition-opacity group-hover:opacity-100">
                          <Tooltip label={t("Remove image")}>
                            <button
                              type="button"
                              onClick={() => handleRemoveImage(image.id)}
                              aria-label={t("Remove image")}
                              className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-black/55 text-white"
                            >
                              <X size={11} />
                            </button>
                          </Tooltip>
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            {!ans.submitted && (
              <button
                type="button"
                onClick={handlePickImageClick}
                className="inline-flex items-center gap-1.5 rounded-md border border-dashed border-[var(--border)] bg-[var(--background)] px-2.5 py-1.5 text-[12px] text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)] hover:text-[var(--primary)]"
              >
                <ImagePlus size={13} />
                {ans.images.length === 0
                  ? t("Attach an image as your answer")
                  : t("Add another image")}
              </button>
            )}
          </div>
        )}

        {saveStates[questionKey] && (
          <div role={saveStates[questionKey] === "saved" ? "status" : "alert"} className="mt-3 text-sm text-[var(--muted-foreground)]">
            {t(saveStates[questionKey] === "saving" ? "Saving answer..."
              : saveStates[questionKey] === "saved" ? "Answer saved."
              : saveStates[questionKey] === "pending" ? "Answer kept on this device. Saving failed; retry when connected."
              : "Could not save the answer. Keep this page open and retry.")}
            {(saveStates[questionKey] === "pending" || saveStates[questionKey] === "failed") && (
              <button className="ml-2 underline" onClick={() => void upsertSingleQuestion(q, ans, idx)}>{t("Retry saving")}</button>
            )}
          </div>
        )}
        {reportFailed && (
          <div role="alert" className="mt-2 text-sm">
            {t("Answers are saved, but the learning record needs to be retried.")}
            <button className="ml-2 underline" onClick={() => {
              lastReportedSignatureRef.current = "";
              setReportRetry((value) => value + 1);
            }}>{t("Retry recording")}</button>
          </div>
        )}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {!ans.submitted ? (
            <button
              onClick={handleSubmit}
              disabled={(() => {
                if (!draftsReady) return true;
                if (isChoice || isConcept) return !ans.selected;
                // For free-text / fill-blank, accept either a typed answer or
                // an image when this question type supports image answers.
                if (ans.typed.trim()) return false;
                if (canAttachImage && ans.images.length > 0) return false;
                return true;
              })()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12px] font-medium text-white transition-opacity disabled:opacity-30"
            >
              <Eye size={13} />
              {t("Check Answer")}
            </button>
          ) : (
            <>
              <span
                className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${VERDICT_BADGES[verdict].className}`}
              >
                {verdict === "ungraded" && isFillBlank && currentUserAnswer
                  ? t("Differs from the reference")
                  : t(VERDICT_BADGES[verdict].label)}
              </span>
              {q && needsJudging(q) && (
                <span
                  role="group"
                  aria-label={t("How did you do?")}
                  className="inline-flex items-center gap-1"
                >
                  {(["correct", "incorrect"] as const).map((choice) => (
                    <button
                      key={choice}
                      type="button"
                      aria-pressed={verdict === choice}
                      onClick={() => recordVerdict(idx, ans, choice)}
                      className="rounded-lg border border-[var(--border)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] aria-pressed:border-[var(--primary)]/60 aria-pressed:text-[var(--foreground)]"
                    >
                      {choice === "correct" ? t("Got it right") : t("Missed it")}
                    </button>
                  ))}
                </span>
              )}
              <button
                onClick={handleReset}
                disabled={saveStates[questionKey] === "saving"}
                className="inline-flex items-center gap-1 rounded-lg bg-[var(--muted)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)]"
              >
                <RotateCcw size={11} />
                {t("Retry")}
              </button>
              {(() => {
                const j = judgments[idx] ?? EMPTY_JUDGMENT;
                const hasJudgment = j.text.length > 0 || j.error !== null;
                return (
                  <button
                    onClick={j.isStreaming ? handleStopAiJudge : handleAiJudge}
                    className="inline-flex items-center gap-1 rounded-lg border border-[var(--primary)]/60 bg-[var(--primary)]/10 px-2.5 py-1.5 text-[12px] font-medium text-[var(--primary)] transition-colors hover:bg-[var(--primary)]/15 disabled:opacity-50"
                  >
                    {j.isStreaming ? (
                      <Square size={10} fill="currentColor" />
                    ) : (
                      <Sparkles size={11} />
                    )}
                    {j.isStreaming
                      ? t("Stop judging")
                      : hasJudgment
                        ? t("Re-judge")
                        : t("AI Judge")}
                  </button>
                );
              })()}
            </>
          )}
        </div>

        {ans.submitted &&
          (() => {
            const judgment = judgments[idx] ?? EMPTY_JUDGMENT;
            const hasJudgment =
              judgment.text.length > 0 ||
              judgment.error !== null ||
              judgment.isStreaming;
            // Default to the reference tab; flip to the judgment tab when
            // the learner first triggers a judge run (set in handleAiJudge).
            const view: AnswerView =
              answerViews[idx] ?? (hasJudgment ? "judgment" : "reference");
            const showReferenceAnswer =
              !isChoice && !isConcept && !!q.correct_answer;
            const showAnyReference = showReferenceAnswer || !!q.explanation;
            if (!showAnyReference && !hasJudgment) return null;

            const collapsed = reviewCollapsed[idx] === true;
            const toggleCollapsed = () =>
              setReviewCollapsed((prev) => ({ ...prev, [idx]: !collapsed }));

            return (
              <div className="mt-3 space-y-2 rounded-lg border border-[var(--border)] bg-[var(--background)] px-3 py-2.5">
                {/* Header bar — when there's no tab strip (only one of
                    reference/judgment is showing) we still render this so
                    the collapse chevron has a home. */}
                {hasJudgment && showAnyReference ? (
                  <div className="flex items-center gap-1 border-b border-[var(--border)]/70 pb-1.5">
                    <button
                      type="button"
                      onClick={() => handleToggleAnswerView("reference")}
                      className={`rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        view === "reference"
                          ? "bg-[var(--primary)]/12 text-[var(--primary)]"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      {t("Reference Answer")}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleToggleAnswerView("judgment")}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors ${
                        view === "judgment"
                          ? "bg-[var(--primary)]/12 text-[var(--primary)]"
                          : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      }`}
                    >
                      <Sparkles size={10} />
                      {t("AI Judgment")}
                      {judgment.isStreaming && (
                        <Loader2 size={10} className="animate-spin" />
                      )}
                    </button>
                    <Tooltip label={collapsed ? t("Expand") : t("Collapse")}>
                      <button
                        type="button"
                        onClick={toggleCollapsed}
                        aria-label={collapsed ? t("Expand") : t("Collapse")}
                        className="ml-auto inline-flex h-5 w-5 items-center justify-center rounded-md text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                      >
                        <ChevronDown
                          size={13}
                          className={`transition-transform ${collapsed ? "-rotate-90" : ""}`}
                        />
                      </button>
                    </Tooltip>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={toggleCollapsed}
                    className="flex w-full items-center gap-1 pb-1.5 text-left"
                  >
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                      {hasJudgment
                        ? t("AI Judgment")
                        : showReferenceAnswer
                          ? t("Reference Answer")
                          : t("Explanation")}
                    </span>
                    <ChevronDown
                      size={13}
                      className={`ml-auto text-[var(--muted-foreground)] transition-transform ${
                        collapsed ? "-rotate-90" : ""
                      }`}
                    />
                  </button>
                )}

                {collapsed ? null : hasJudgment && view === "judgment" ? (
                  <div>
                    {judgment.error ? (
                      <div className="rounded-md border border-red-200 bg-red-50 px-2 py-1 text-[12px] text-red-700 dark:border-red-950/50 dark:bg-red-950/20 dark:text-red-300">
                        {calmActionError(new Error(judgment.error))}
                      </div>
                    ) : judgment.text ? (
                      <div className="text-[13px] leading-relaxed text-[var(--foreground)]">
                        <MarkdownRenderer
                          content={judgment.text}
                          variant="prose"
                          enableMath
                        />
                      </div>
                    ) : (
                      <div className="text-[12px] text-[var(--muted-foreground)]">
                        {t("Judging...")}
                      </div>
                    )}
                  </div>
                ) : (
                  <>
                    {showReferenceAnswer && (
                      <div data-anim="fold">
                        <div className="text-[13px] leading-relaxed text-[var(--foreground)]">
                          <MarkdownRenderer
                            content={
                              q.question_type === "coding" &&
                              !q.correct_answer.trimStart().startsWith("```")
                                ? `\`\`\`python\n${q.correct_answer}\n\`\`\``
                                : q.correct_answer
                            }
                            variant="prose"
                            enableMath
                          />
                        </div>
                      </div>
                    )}
                    {q.explanation && (
                      <div>
                        {(showReferenceAnswer || hasJudgment) && (
                          <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">
                            {t("Explanation")}
                          </div>
                        )}
                        <div className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
                          <MarkdownRenderer
                            content={q.explanation}
                            variant="prose"
                            enableMath
                          />
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            );
          })()}
      </div>
    </div>
  );
}
