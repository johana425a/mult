/**
 * Why nothing can be sent from the companion right now; empty when it can.
 *
 * The conversation and the document are separate things. Only a conversation
 * that is still being opened hides its messages; a document that is missing
 * stops the next question, and the companion says so.
 */
export type ReadingSendBlock =
  | ""
  | "conversation"
  | "opening"
  | "no_material"
  | "preparing"
  | "failed"
  | "not_open";

export function readingSendBlock({ conversationOpen, status, opening, open }: {
  conversationOpen: boolean;
  /** Status of the chosen tab's document; undefined when there is no tab. */
  status: string | undefined;
  opening: boolean;
  /** The chosen tab's document is the one the reader shows. */
  open: boolean;
}): ReadingSendBlock {
  if (!conversationOpen) return "conversation";
  if (!status) return "no_material";
  if (status === "failed") return "failed";
  if (status !== "ready") return "preparing";
  if (open) return "";
  return opening ? "opening" : "not_open";
}

/** What the companion says about it. A document that is just opening needs no words. */
export const READING_SEND_BLOCK_NOTE: Partial<Record<ReadingSendBlock, string>> = {
  no_material: "Add a material to ask about it.",
  preparing: "This material is still being prepared. You can ask as soon as it is ready.",
  failed: "This material could not be prepared. Retry it or choose another one to go on asking.",
  not_open: "No material of this collection is open. Choose one in the contents to go on asking.",
};
