import assert from "node:assert/strict";
import test from "node:test";

import type { MessageItem } from "@/features/chat/ChatStateAdapter";
import type { StreamEvent } from "@/features/chat/model/protocol";
import { buildChatMarkdown } from "@/lib/chat-export";
import { buildConversationNotebookSave } from "@/lib/conversation-notebook-save";
import { messageTranscripts } from "@/lib/message-transcript";

function toolResult(toolMetadata: Record<string, unknown>): StreamEvent {
  return {
    type: "tool_result",
    content: "",
    metadata: { tool_metadata: toolMetadata },
  } as unknown as StreamEvent;
}

const quiz: MessageItem = {
  role: "assistant",
  content: "Here are your questions.",
  capability: "deep_question",
  events: [
    {
      type: "result",
      content: "",
      metadata: {
        summary: {
          results: [
            {
              qa_pair: {
                question_id: "q_1",
                question: "What is $K_m$?",
                question_type: "choice",
                options: { A: "A concentration", B: "A speed" },
                correct_answer: "A",
                explanation: "It is where the speed is half of Vmax.",
              },
            },
            {
              qa_pair: {
                question_id: "q_2",
                question: "Explain Vmax.",
                question_type: "written",
                correct_answer: "The speed of a saturated enzyme.",
              },
            },
          ],
        },
      },
    } as unknown as StreamEvent,
  ],
};

const lesson: MessageItem = {
  role: "assistant",
  content: "",
  capability: "mastery_path",
  events: [
    toolResult({
      mastery_question: {
        question_id: "m1",
        prompt: "Which one rises?",
        options: [
          { label: "A", body: "Km" },
          { label: "B", body: "Vmax" },
        ],
        teaching_text: "A competitive inhibitor takes the place of the substrate.",
        lead_in: "Try this one.",
      },
    }),
  ],
};

const graded: MessageItem = {
  role: "assistant",
  content: "",
  capability: "mastery_path",
  events: [
    toolResult({
      mastery_grade: {
        result: {
          question_id: "m1",
          is_correct: false,
          learner_answer: "B",
          correct_label: "A",
          correct_body: "Km",
          explanation: "Vmax stays.",
        },
      },
    }),
  ],
};

test("a saved quiz keeps its questions, and the answers after them", () => {
  const save = buildConversationNotebookSave(
    [{ role: "user", content: "Three questions please" }, quiz],
    {
      source: "chat",
      fallbackTitle: "Chat",
      activeCapability: "deep_question",
      language: "en",
      sessionId: "s1",
    },
  );
  assert.equal(
    save.modalMessages[1].content,
    [
      "Here are your questions.",
      "**Question 1**",
      "What is $K_m$?",
      "- A. A concentration\n- B. A speed",
      "**Question 2**",
      "Explain Vmax.",
      "**Answers and explanations**",
      "**Question 1** A. A concentration",
      "It is where the speed is half of Vmax.",
      "**Question 2** The speed of a saturated enzyme.",
    ].join("\n\n"),
  );
  // The learner's own message is theirs, letter for letter.
  assert.equal(save.modalMessages[0].content, "Three questions please");
});

test("a saved lesson keeps what was taught, asked and answered", () => {
  const [text] = messageTranscripts([lesson, { role: "user", content: "B" } as MessageItem, graded]);
  assert.equal(
    text,
    [
      "A competitive inhibitor takes the place of the substrate.",
      "Try this one.",
      "**Question**",
      "Which one rises?",
      "- A. Km\n- B. Vmax",
      "**Your answer** B",
      "Not quite · Answer: A. Km",
      "Vmax stays.",
    ].join("\n\n"),
  );
  assert.equal(messageTranscripts([lesson])[0].includes("Not quite"), false);
});

test("a lesson that the card holds back stays out until the answer", () => {
  const held: MessageItem = {
    ...lesson,
    events: [
      toolResult({
        mastery_question: {
          question_id: "m1",
          prompt: "Which one rises?",
          teaching_text: "Km rises.",
          teaching_after: true,
        },
      }),
    ],
  };
  assert.equal(messageTranscripts([held])[0].includes("Km rises."), false);
  assert.equal(messageTranscripts([held, graded])[0].includes("Km rises."), true);
});

test("an exported conversation holds its cards, and a plain message is not touched", () => {
  const markdown = buildChatMarkdown([
    { role: "user", content: "Hi" },
    quiz,
    { role: "assistant", content: "  Plain **text**  " },
  ]);
  assert.match(markdown, /What is \$K_m\$\?/);
  assert.match(markdown, /\*\*Answers and explanations\*\*/);
  assert.match(markdown, /Plain \*\*text\*\*/);
  assert.deepEqual(messageTranscripts([{ content: "  Plain **text**  " }]), ["  Plain **text**  "]);
});
