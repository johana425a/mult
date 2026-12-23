"use client";

/**
 * FollowupChatComposer — the main chat composer, routing its sends into
 * ``QuizFollowupController`` instead of the unified chat context, so the
 * follow-up tab's composer surface (look, controls, @space popup, KB
 * picker, attachments, LLM selector, picker dialogs) matches the main chat
 * composer exactly.
 *
 * The composer machinery itself lives in ``StandaloneComposer``; this file
 * only holds what is specific to a quiz follow-up: the capability label,
 * the follow-up ``config``, and the answer images that ride along with the
 * very first send.
 */

import { memo, useCallback, useMemo, useRef, useState } from "react";
import { MessageSquare } from "lucide-react";
import { useTranslation } from "react-i18next";

import StandaloneComposer, {
  type StandaloneComposerSubmission,
} from "@/components/chat/home/StandaloneComposer";
import {
  type QuizFollowupTabContext,
  useFollowupThread,
  useQuizFollowupController,
} from "@/context/QuizFollowupContext";
import { useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import type { LLMSelection } from "@/features/chat/model/protocol";
import {
  hasPendingAskUser,
  REPLY_KEPT_FOR_NEWER_QUESTION,
  REPLY_SENT_AS_NEW_MESSAGE,
} from "@/lib/ask-user-state";
import { learnerNotice } from "@/lib/learner-failure";
import { notify } from "@/lib/notifications";
import { buildQuizFollowupConfig } from "@/lib/quiz-types";
import { buildSelectionTutorConfig } from "@/lib/selection-tutor";

// Single-capability list — the follow-up tab is locked to "chat".
const FOLLOWUP_CAPABILITIES = [
  {
    value: "",
    label: "Chat",
    description: "Flexible conversation with any tool",
    icon: MessageSquare,
    allowedTools: [],
  },
];

/** What a send tells the tutor about the question or passage of the tab. */
export function followupConfig(context: QuizFollowupTabContext): Record<string, unknown> {
  if (context.tutorSelection) return buildSelectionTutorConfig(context.tutorSelection);
  return buildQuizFollowupConfig(
    context.question,
    context.userAnswer,
    context.verdict,
    context.parentQuizSessionId,
    {
      userAnswerImageFilenames: context.answerImages.map((image) => image.filename),
      aiJudgment: context.aiJudgment,
    },
  );
}

/** What this conversation is for, before anything is asked. */
export function followupHint(context: QuizFollowupTabContext): string {
  return context.tutorSelection
    ? "Ask anything about the selected text."
    : "Ask anything about this question, your answer, or the AI judgment.";
}

interface FollowupChatComposerProps {
  context: QuizFollowupTabContext;
}

function FollowupChatComposerImpl({ context }: FollowupChatComposerProps) {
  const { t, i18n } = useTranslation();
  const prefillInputRef = useRef<((text: string) => void) | null>(null);
  const controller = useQuizFollowupController();
  const thread = useFollowupThread(context.questionKey);

  // The learner's choice here, else the model this chat used before, else the
  // one of the conversation it was opened from.
  const conversation = useChatStateAdapter().state.llmSelection;
  const [picked, setPicked] = useState<LLMSelection | null>();
  const llmSelection = [picked, thread.llmSelection, conversation].find((one) => one !== undefined);

  // Until the server has the conversation, nothing of the question has arrived.
  const isFirstSend = !thread.sessionId;

  // A turn paused on an ask_user card is still "streaming", but typing an
  // answer is exactly how it moves forward — the composer stays live.
  const awaitingUserReply = hasPendingAskUser(
    thread.messages[thread.messages.length - 1]?.events,
  );

  const handleSubmit = useCallback(
    (submission: StandaloneComposerSubmission) => {
      // The learner's own answer images belong to the question, not to the
      // composer — they ride along once, on the send that opens the thread.
      const answerImageAttachments = isFirstSend
        ? context.answerImages
            .map((image) => {
              if (image.base64) {
                return {
                  type: "image",
                  base64: image.base64,
                  filename: image.filename,
                  mime_type: image.mime,
                } as const;
              }
              if (image.url) {
                return {
                  type: "image",
                  url: image.url,
                  filename: image.filename,
                  mime_type: image.mime,
                } as const;
              }
              return null;
            })
            .filter(
              (entry): entry is NonNullable<typeof entry> => entry !== null,
            )
        : [];

      // Memory references ride on ``config`` — same convention as the
      // main chat sendMessage path.
      const config = followupConfig(context);
      if (submission.memoryReferences.length > 0) {
        config.memory_references = submission.memoryReferences;
      }

      const send = () => controller.sendMessage({
        questionKey: context.questionKey,
        content: submission.content,
        attachments: [...answerImageAttachments, ...submission.attachments],
        config,
        language: context.language,
        knowledgeBases: submission.knowledgeBases,
        notebookReferences: submission.notebookReferences,
        historyReferences: submission.historyReferences,
        bookReferences: submission.bookReferences,
        questionNotebookReferences: submission.questionNotebookReferences,
        persona: submission.persona ?? undefined,
        llmSelection: submission.llmSelection,
      });

      // A turn paused on a question: what the learner typed is their answer,
      // not a new message. See ChatWorkspace's handleSend for the same routing,
      // including what happens to the text when the question is gone.
      if (awaitingUserReply) {
        return controller
          .submitAskUserReply(context.questionKey, { text: submission.content })
          .then((sent) => {
            if (sent) return false;
            if (send()) {
              notify(t(REPLY_SENT_AS_NEW_MESSAGE));
              return true;
            }
            notify(t(REPLY_KEPT_FOR_NEWER_QUESTION), { tone: "info" });
            prefillInputRef.current?.(submission.content);
            return false;
          })
          .catch(() => {
            notify(learnerNotice("answer_confirm", i18n?.language), { tone: "info" });
            prefillInputRef.current?.(submission.content);
            return false;
          });
      }
      if (!send()) prefillInputRef.current?.(submission.content);
    },
    [awaitingUserReply, context, controller, i18n?.language, isFirstSend, t],
  );

  const handleCancelStreaming = useCallback(
    () => controller.stop(context.questionKey),
    [context.questionKey, controller],
  );

  const hasMessages = useMemo(
    () => thread.messages.some((m) => m.role !== "system"),
    [thread.messages],
  );

  return (
    <StandaloneComposer
      capabilities={FOLLOWUP_CAPABILITIES}
      hasMessages={hasMessages}
      isStreaming={thread.isStreaming}
      awaitingUserReply={awaitingUserReply}
      onSubmit={handleSubmit}
      onCancelStreaming={handleCancelStreaming}
      prefillInputRef={prefillInputRef}
      llmSelection={llmSelection}
      onLLMSelectionChange={setPicked}
      conversationId={`side:${context.questionKey}`}
      inputPlaceholder={t(followupHint(context))}
    />
  );
}

const FollowupChatComposer = memo(FollowupChatComposerImpl);
export default FollowupChatComposer;

export type { FollowupChatComposerProps };
