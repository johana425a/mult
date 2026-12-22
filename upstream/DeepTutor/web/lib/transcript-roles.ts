/** Who speaks in a saved or exported conversation, as interface text keys. */

export type RoleName = "User" | "Assistant" | "System";

export function roleName(role: string): RoleName {
  if (role === "user") return "User";
  if (role === "assistant") return "Assistant";
  return "System";
}

/** Records saved by earlier versions name the speakers in English. */
export function withLocalRoles(
  transcript: string,
  t: (key: string) => string,
): string {
  return transcript.replace(
    /^## (User|Assistant|System)$/gm,
    (_line, name: string) => `## ${t(name)}`,
  );
}
