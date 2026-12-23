import { apiFetch, apiUrl } from "@/lib/api";

/** What was saved from a damaged file (integration/database_rescue.py). */
export interface RescuedFile {
  what: "conversations" | "workspaces" | "learning" | "classroom" | "models" | "reading" | "tasks" | "usage";
  /** Where the damaged file was kept. */
  kept: string;
  /** Rows that could be read, by table. */
  saved: Record<string, number>;
}

export async function loadRescuedFiles(): Promise<RescuedFile[]> {
  const response = await apiFetch(apiUrl("/api/system/rescued-files"));
  if (!response.ok) return [];
  const { files } = (await response.json()) as { files?: RescuedFile[] };
  return Array.isArray(files) ? files.filter(({ what }) => what in TEXTS) : [];
}

export async function forgetRescuedFiles(files: RescuedFile[]): Promise<void> {
  await apiFetch(apiUrl("/api/system/rescued-files/seen"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kept: files.map(({ kept }) => kept) }),
  });
}

/** What to say when some rows came back, and when none did. */
const TEXTS: Record<RescuedFile["what"], [string, string]> = {
  conversations: [
    "The file with your conversations was damaged. {{rows}} messages could be read and are back; some may be missing.",
    "The file with your conversations was damaged and could not be read, so the list starts empty.",
  ],
  workspaces: [
    "The list of your workspaces was damaged. What could be read is back. If one is missing, choose “Add workspace” and open its folder; its conversations come along.",
    "The list of your workspaces was damaged and could not be read. Choose “Add workspace” and open their folders; their conversations come along.",
  ],
  learning: [
    "The file with your learning progress was damaged. What could be read is back; some may be missing.",
    "The file with your learning progress was damaged and could not be read, so it starts empty.",
  ],
  classroom: [
    "The file with your list of lessons and your model connections was damaged. What could be read is back. If a model does not answer any more, set it up again in the settings.",
    "The file with your list of lessons and your model connections was damaged and could not be read. Set up your model again in the settings.",
  ],
  models: [
    "The file with your models and keys was damaged. What could be read is back.",
    "The file with your models and keys was damaged and could not be read. Connect your model again in the settings.",
  ],
  reading: [
    "The list of your reading materials was damaged. What could be read is back; some may be missing.",
    "The list of your reading materials was damaged and could not be read, so it starts empty. The files themselves are still there.",
  ],
  tasks: [
    "The file with your tasks was damaged. What could be read is back; some may be missing.",
    "The file with your tasks was damaged and could not be read, so the list starts empty.",
  ],
  usage: [
    "The record of your model usage was damaged. What could be read is back, so earlier totals may be too low.",
    "The record of your model usage was damaged and could not be read, so the totals start at zero.",
  ],
};

/** A sentence for the learner, and the number that belongs in it. */
export function rescuedText({ what, saved }: RescuedFile): [string, { rows: number }] {
  const rows = (what === "conversations" ? saved.messages : Object.values(saved).reduce((a, b) => a + b, 0)) || 0;
  return [TEXTS[what][rows ? 0 : 1], { rows }];
}
