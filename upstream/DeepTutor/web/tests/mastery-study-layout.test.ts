import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

function source(file: string): string {
  return readFileSync(path.resolve(process.cwd(), file), "utf8");
}

/**
 * AssistantResponse is shared by every chat surface and reads both viewer
 * context even when a mastery turn has no reading attachment.
 * Missing the provider makes an existing assistant message throw during
 * render, before the bare `/sessions` route can initialise its new session.
 */
test("the mastery study route provides every shared chat viewer context", () => {
  const layout = source("app/(workspace)/layout.tsx");
  const sessionLayout = source("app/(workspace)/learning/mastery/[pathId]/sessions/layout.tsx");
  assert.doesNotMatch(sessionLayout, /ChatRuntimeProvider|ReadingProvider|WatchingProvider/);
  assert.match(sessionLayout, /<QuizFollowupProvider>/);
  assert.match(sessionLayout, /<GeogebraTabProvider>/);
  const response = source("components/common/AssistantResponse.tsx");

  assert.match(response, /useReading\(\)/);
  assert.match(layout, /import \{ ReadingProvider \}/);
  assert.match(layout, /<ReadingProvider>/);
  assert.match(layout, /<ChatRuntimeProvider>/);
});

test("mastery study exposes the shared transcript navigation and save actions", () => {
  const study = source("components/space/learning/MasteryStudy.tsx");

  assert.match(study, /<TurnNavigator/);
  assert.match(study, /data-chat-column="true"/);
  assert.match(study, /<SaveToNotebookModal/);
  assert.match(study, /aria-label=\{t\("Save to Notebook"\)\}/);
  assert.match(study, /source: "mastery_path"/);
});

test("only a chapter summary the learner finished is put away for good", () => {
  // "Review" and "done for today" leave the module waiting for "continue".
  // Remembering those too hid the card, and the way on, for ever.
  const study = source("components/space/learning/MasteryStudy.tsx");

  assert.match(study, /if \(action === "continue"\) ackSummary\(\);\s+else setSummaryAck\(true\);/);
});

test("the summary and review buttons ask the tutor for what they promise", () => {
  // The server only moves the course; without a message the learner pressed
  // "next module" or "3 more questions" and nothing happened. A stored prompt
  // does not help here: only the ordinary chat page reads it.
  const study = source("components/space/learning/MasteryStudy.tsx");

  assert.match(study, /if \(action === "continue"\) submit\(t\("Let's start the next module\."\)\);/);
  assert.match(study, /if \(action === "review"\)\s+submit\(t\("Let's go over my weak points in this module/);
  assert.match(study, /submit\(t\("Give me 3 more practice questions\."\)\)/);
  assert.doesNotMatch(study, /setPendingPrompt\(t\(/);
});

test("skipping from the bar settles the card that shows the question", () => {
  // The server call alone left the card open; an answer picked on it then was
  // replaced by the next question and counted for nothing.
  const study = source("components/space/learning/MasteryStudy.tsx");
  const skip = /const skipPendingFromApi = useCallback\(async \(\) => \{([\s\S]+?)\n  \}, \[/.exec(study)![1];

  assert.match(skip, /if \(openMasteryQuestion && openQuestionElement\(\)\) \{\s+skipMasteryQuestion\(openMasteryQuestion\.questionId\);\s+return;/);
  assert.ok(skip.indexOf("skipMasteryQuestion(") < skip.indexOf("skipPendingQuestion("));
});

test("the bar about a waiting question stays away while the question is in view", () => {
  const study = source("components/space/learning/MasteryStudy.tsx");

  assert.match(study, /useOnScreen\(messagesContainerRef, openQuestionElement\)/);
  assert.match(study, /has_pending_question && !openQuestionVisible && \(/);
});

test("a changed mode and a goal without an outline both say how to go on", () => {
  // Pressing "Learn" moved the conversation there and showed nothing at all.
  const study = source("components/space/learning/MasteryStudy.tsx");

  assert.match(study, /modeOpenedAt === state\.messages\.length && !state\.isStreaming \?/);
  assert.match(study, /needsOutline \? \(\s+<button[\s\S]{0,80}onClick=\{\(\) =>\s+changeMode\(\s+"outline"/);
  assert.match(source("components/space/learning/StudyOutline.tsx"), /total === 0 \? \(\s+<p/);
});
