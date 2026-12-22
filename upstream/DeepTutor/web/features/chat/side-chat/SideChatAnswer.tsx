"use client";

import { useMemo, type ReactNode } from "react";
import {
  AskUserOptions,
  extractMessageSegments,
  leadingTraceEvents,
} from "@/components/chat/home/AskUserOptions";
import { StoppedLine, TurnFailureLine } from "@/features/chat/messages/TurnEndLine";
import { StreamingStatus, TraceFlow } from "@/features/chat/trace";
import { useSmoothStreamText } from "@/hooks/useSmoothStreamText";
import type { SubmitUserReply } from "@/hooks/use-card-submission";
import { hasOpenQuestion } from "@/lib/ask-user-state";

import type { SideChatEnd, SideChatMessage } from "./SideChatRunner";

/**
 * One answer beside the main chat: its activity, its text and any question to
 * the learner, in the order in which they came, as the main chat shows them.
 */
export function SideChatAnswer({
  message,
  isStreaming,
  isLast,
  renderText,
  onSubmitUserReply,
}: {
  message: SideChatMessage;
  isStreaming: boolean;
  /** Nothing follows, so an open question can still be answered. */
  isLast: boolean;
  renderText: (text: string) => ReactNode;
  onSubmitUserReply: SubmitUserReply;
}) {
  const segments = useMemo(
    () =>
      extractMessageSegments(message.events, message.content, {
        streaming: isStreaming,
        passed: !isLast,
      }),
    [message.events, message.content, isStreaming, isLast],
  );
  const hasInlineAskUser = segments.some((segment) => segment.kind === "ask_user");
  // Rounds that ran after a card render below it, so this top trace keeps
  // only what came before.
  const headerTraceEvents = useMemo(
    () => leadingTraceEvents(message.events, segments),
    [message.events, segments],
  );
  const smoothedContent = useSmoothStreamText(message.content, isStreaming);

  return (
    <div className="flex flex-col gap-1.5">
      <TraceFlow events={headerTraceEvents} isStreaming={isStreaming} />
      {hasInlineAskUser ? (
        segments.map((segment) =>
          segment.kind === "text" ? (
            segment.text ? <div key={segment.key}>{renderText(segment.text)}</div> : null
          ) : segment.kind === "trace" ? (
            <TraceFlow key={segment.key} events={segment.events} isStreaming={isStreaming} />
          ) : segment.kind === "ask_user" ? (
            <AskUserOptions key={segment.key} data={segment.data} onSubmit={onSubmitUserReply} />
          ) : // A mastery question cannot be posed here: a side chat does not
          // mount the course tools.
          null,
        )
      ) : smoothedContent ? (
        renderText(smoothedContent)
      ) : null}
      <StreamingStatus
        events={message.events ?? []}
        isStreaming={isStreaming}
        content={message.content}
        traceBounds={message.trace}
        questionOpen={isLast && !isStreaming && hasOpenQuestion(message.events)}
      />
    </div>
  );
}

/** How the last answer ended, when it is not complete, and a way to go on. */
export function SideChatEndLine({
  end,
  language,
  onRetry,
}: {
  end: SideChatEnd | null;
  language?: string;
  onRetry?: () => void;
}) {
  if (!end) return null;
  if (end.kind === "stopped") return <StoppedLine language={language} onRegenerate={onRetry} />;
  return (
    <TurnFailureLine
      kind={end.failure}
      language={language}
      partial={end.partial}
      empty={end.empty}
      onRetry={onRetry}
    />
  );
}
