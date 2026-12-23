import type { RunEvent, RunMode } from "@/components/memory/useMemoryRun";

/**
 * What a run says to the learner (ADR 0097).
 *
 * The server reports a run as machine events ("chunked", "kept=2"). Here each
 * event becomes a sentence, or nothing when it means nothing to a learner.
 * What the model was sent and what it answered stay on the part they belong
 * to, for whoever wants to look.
 */
export interface RunPart {
  kind: "part";
  id: string;
  mode: RunMode;
  number: number;
  total: number | null;
  /** The model gave nothing usable the first time and is asked once more. */
  again: boolean;
  state: "reading" | "read" | "failed";
  systemPrompt: string;
  userPrompt: string;
  response: string;
}

export interface RunNote {
  kind: "note";
  id: string;
  tone: "ok" | "warn" | "muted";
  /** A locale key and its values. */
  text: string;
  values?: Record<string, string | number>;
  /** A sentence of the server, already meant for people; shown instead. */
  problem?: string;
}

export type RunLine = RunPart | RunNote;

const EDIT_TEXT: Record<string, string> = {
  replace: "Corrected one point",
  delete: "Removed one point",
  insert: "Added one point",
};

export function describeRun(
  events: RunEvent[],
  startedMode: RunMode,
  layer: "L2" | "L3",
): RunLine[] {
  const lines: RunLine[] = [];
  let mode = startedMode;
  let total: number | null = null;
  let part: RunPart | null = null;
  let finished = true;
  let leftOut = false;
  /** Parts beyond the number the learner allows. */
  let unread = 0;

  const note = (
    seq: number,
    tone: RunNote["tone"],
    text: string,
    values?: RunNote["values"],
  ) => {
    lines.push({ kind: "note", id: `note-${seq}`, tone, text, values });
  };

  for (const { seq, payload } of events) {
    const count = (key: string) =>
      typeof payload[key] === "number" ? (payload[key] as number) : 0;
    const words = (key: string) =>
      typeof payload[key] === "string" ? (payload[key] as string) : "";

    switch (payload.stage) {
      case "trace_loaded":
        note(
          seq,
          "muted",
          layer === "L2"
            ? "Study records: {{total}}, not read yet: {{fresh}}"
            : "Key points: {{total}}, not read yet: {{fresh}}",
          {
            total: count("total") || count("total_l2_entries"),
            fresh: count("new") || count("new_l2_entries"),
          },
        );
        break;
      case "chunked":
        unread = count("left");
        break;
      case "progress":
        if (["update", "audit", "dedup"].includes(words("mode"))) {
          mode = words("mode") as RunMode;
          total = count("total") || null;
          part = null;
          leftOut = false;
        }
        break;
      case "llm_io_start": {
        const next: RunPart = {
          kind: "part",
          id: `part-${seq}`,
          mode,
          number: count("turn") || 1,
          total,
          again: part !== null,
          state: "reading",
          systemPrompt: words("system_prompt"),
          userPrompt: words("user_prompt"),
          response: "",
        };
        part = next;
        lines.push(next);
        break;
      }
      case "llm_io_delta":
        if (part) part.response += words("delta");
        break;
      case "llm_io_end":
        if (part) {
          part.response = words("response") || part.response;
          part.state = words("error") ? "failed" : "read";
        }
        break;
      case "facts_extracted":
        if ("edits" in payload) {
          note(
            seq,
            "muted",
            mode === "dedup"
              ? "Nothing repeats"
              : "Nothing to correct in this part",
          );
        } else if (count("added") > 0) {
          note(seq, "ok", "Points noted: {{n}}", { n: count("added") });
        } else if (!leftOut) {
          note(seq, "muted", "Nothing to note in this part");
        }
        break;
      case "refs_dropped":
        leftOut = true;
        note(
          seq,
          "warn",
          "One point does not match its source and was left out: {{text}}",
          { text: words("text") },
        );
        break;
      case "op_applied":
        if ("applied" in payload) {
          if (count("applied") > 0)
            note(seq, "ok", "Repeats merged: {{n}}", { n: count("applied") });
        } else {
          note(seq, "ok", EDIT_TEXT[words("op")] ?? EDIT_TEXT.replace);
        }
        break;
      case "op_rejected":
        note(seq, "warn", "One change did not fit and was left out");
        break;
      case "undo_applied":
        note(seq, "muted", "The last change was taken back");
        break;
      case "no_answer":
        finished = false;
        note(
          seq,
          "warn",
          mode === "update"
            ? "The model gave no usable answer. This part is read again next time."
            : "The model gave no usable answer, so nothing was changed.",
        );
        break;
      case "waiting":
        note(
          seq,
          "warn",
          "The model cannot be reached just now. This goes on by itself.",
        );
        break;
      case "done":
        // Joining double sources follows on its own and says nothing.
        if ("rewrote" in payload) break;
        if (payload.no_new_input) {
          finished = false;
          note(seq, "muted", "Nothing new to read");
        } else if (payload.no_doc) {
          finished = false;
          note(seq, "muted", "There is nothing here yet. Update it first.");
        }
        break;
      case "cancelled":
        note(seq, "muted", "Stopped. What was finished is saved.");
        break;
      case "error":
        lines.push({
          kind: "note",
          id: `note-${seq}`,
          tone: "warn",
          text:
            startedMode === "update"
              ? "What was finished is saved. The rest is read next time."
              : "What was finished is saved.",
          problem: words("message"),
        });
        break;
      case "run_ended":
        if (payload.status !== "done") break;
        if (unread > 0) {
          note(
            seq,
            "warn",
            startedMode === "update"
              ? "As many parts as you allow were read. Parts still to read: {{n}}. Start once more to go on."
              : "As many parts as you allow were compared. Not compared: {{n}}. Allow more parts to compare them too.",
            { n: unread },
          );
        } else if (finished) note(seq, "ok", "Finished");
        break;
    }
  }
  return lines;
}

/** "Part 2 of 3"; when looking for repeats, the same text is read again. */
export function partTitle(part: RunPart): Pick<RunNote, "text" | "values"> {
  if (part.mode === "dedup")
    return {
      text: "Looking for repeats, time {{n}}",
      values: { n: part.number },
    };
  return part.total
    ? {
        text: "Part {{n}} of {{total}}",
        values: { n: part.number, total: part.total },
      }
    : { text: "Part {{n}}", values: { n: part.number } };
}
