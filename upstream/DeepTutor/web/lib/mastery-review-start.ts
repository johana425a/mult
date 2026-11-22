import i18n from "i18next";

import {
  setReviewFocus,
  skipPendingQuestion,
} from "@/lib/learning-api";
import { masterySessionsRoute } from "@/lib/learning-routes";
import { MASTERY_OPENING_SCOPE } from "@/lib/mastery-mode";
import { setPendingPrompt } from "@/lib/pending-prompt";

export interface StartMasteryReviewInput {
  pathId: string;
  objectiveId: string;
  objectiveName: string;
  /** Content workspace that owns the path. Defaults to the active workspace. */
  workspaceId?: string;
}

export interface StartMasteryReviewPorts {
  prompt: (text: string) => void;
  skip: (pathId: string) => Promise<unknown>;
  focus: (pathId: string, objectiveId: string) => Promise<unknown>;
  route: (pathId: string) => string;
  navigate: (url: string) => void;
}

function defaultPorts(workspaceId?: string): StartMasteryReviewPorts {
  return {
    prompt: (text) => setPendingPrompt(text, MASTERY_OPENING_SCOPE),
    skip: (pathId) => skipPendingQuestion(pathId, workspaceId),
    focus: (pathId, objectiveId) =>
      setReviewFocus(pathId, objectiveId, workspaceId),
    route: (pathId) => masterySessionsRoute(pathId, undefined, workspaceId),
    navigate: (url) => window.location.assign(url),
  };
}

export interface StartMasteryStudyInput {
  pathId: string;
  objectiveName: string;
  workspaceId?: string;
}

export interface StartMasteryStudyPorts {
  prompt: (text: string) => void;
  skip: (pathId: string) => Promise<unknown>;
  route: (pathId: string) => string;
  navigate: (url: string) => void;
}

function defaultStudyPorts(workspaceId?: string): StartMasteryStudyPorts {
  return {
    prompt: (text) => setPendingPrompt(text, MASTERY_OPENING_SCOPE),
    skip: (pathId) => skipPendingQuestion(pathId, workspaceId),
    route: (pathId) => masterySessionsRoute(pathId, undefined, workspaceId),
    navigate: (url) => window.location.assign(url),
  };
}

/**
 * The one way to start a mastery study session.
 *
 * Like review, it owns the fresh draft route so a refresh cannot drop the
 * learner back on the onboarding card. Unlike review it does not write a
 * review focus: study may teach before checking understanding.
 */
export async function startMasteryStudy(
  { pathId, objectiveName, workspaceId }: StartMasteryStudyInput,
  ports: StartMasteryStudyPorts = defaultStudyPorts(workspaceId),
): Promise<void> {
  const zh = String(i18n.language || "").toLowerCase().startsWith("zh");
  ports.prompt(
    zh
      ? `请教我「${objectiveName}」。先讲解核心原理，然后出一道选择题检查我是否理解。`
      : `Teach me "${objectiveName}". Explain the core idea first, then ask one multiple-choice question to check my understanding.`,
  );
  await Promise.race([
    ports.skip(pathId).catch(() => undefined),
    new Promise((resolve) => setTimeout(resolve, 2000)),
  ]);
  const destination = new URL(ports.route(pathId), "http://deeptutor.local");
  destination.searchParams.set("draft", String(Date.now()));
  ports.navigate(`${destination.pathname}${destination.search}`);
}

/**
 * The one way to start a mastery review.
 *
 * Callers know only the path, objective, and name. Ordering (stale card →
 * focus → opening → fresh draft navigation) is an implementation detail, so a
 * future change cannot leave one surface starting reviews differently.
 */
export async function startMasteryReview(
  { pathId, objectiveId, objectiveName, workspaceId }: StartMasteryReviewInput,
  ports: StartMasteryReviewPorts = defaultPorts(workspaceId),
): Promise<void> {
  const zh = String(i18n.language || "").toLowerCase().startsWith("zh");
  ports.prompt(
    zh
      ? `考我「${objectiveName}」，先出一道选择题。`
      : `Quiz me on "${objectiveName}". Start with one multiple-choice question.`,
  );

  await Promise.race([
    ports.skip(pathId).catch(() => undefined),
    new Promise((resolve) => setTimeout(resolve, 2000)),
  ]);
  // Focus decides which question is posed; give a slow local write more room
  // than the stale-card cleanup.
  await Promise.race([
    ports.focus(pathId, objectiveId).catch(() => undefined),
    new Promise((resolve) => setTimeout(resolve, 4000)),
  ]);

  const destination = new URL(ports.route(pathId), "http://deeptutor.local");
  destination.searchParams.set("mode", "review");
  destination.searchParams.set("objective_id", objectiveId);
  destination.searchParams.set("objective_name", objectiveName);
  destination.searchParams.set("created_reason", "start_review");
  destination.searchParams.set("draft", String(Date.now()));
  ports.navigate(`${destination.pathname}${destination.search}`);
}
