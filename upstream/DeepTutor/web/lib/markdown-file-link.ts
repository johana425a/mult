/**
 * Links that name a file instead of an address.
 *
 * A model that wrote a file often links it: `[report](out/report.md)`,
 * `[plan](D:\notes\plan.md)`. A browser reads such a target as a page of this
 * app, so a click left the conversation for "page not found". The Markdown
 * renderers get these links under a scheme of their own and show them with
 * `FilePathLink`, which never navigates.
 */
const FILE_LINK_PREFIX = "file-path:";

/** First parts of the addresses this app has; a test compares them with `app/`. */
export const APP_ADDRESSES = new Set([
  "admin", "agents", "api", "avatar-preview", "chat", "co-writer", "connect", "courses", "education",
  "handoff", "kanban", "knowledge-bases", "learning", "login", "memory", "notebooks", "partners",
  "profile", "register", "session-handoff", "settings", "space", "today", "whisper", "workspace-agent",
]);

function decoded(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function namesAFile(target: string): boolean {
  if (/^(?:[a-z]:[\\/]|file:|\\\\)/i.test(target)) return true;
  // `app.py:42` is a line of a file; no address in use has a dot before its colon.
  if (/^[a-z][a-z\d+-]*:/i.test(target) || /^(?:$|[#?]|\/\/)/.test(target)) return false;
  if (!target.startsWith("/")) return true;
  const first = target.slice(1).split(/[/?#]/, 1)[0];
  return first !== "" && !APP_ADDRESSES.has(first);
}

/** The target a renderer gets for a link as the model wrote it. */
export function linkTarget(href: string): string {
  if (/^www\./i.test(href)) return `https://${href}`;
  const target = decoded(href);
  if (!namesAFile(target)) return href;
  const path = target.replace(/^file:\/*(?=[a-z]:)/i, "").replace(/^file:\/\/(?=\/)/i, "");
  return `${FILE_LINK_PREFIX}${encodeURIComponent(path)}`;
}

/** The path in a link made by `linkTarget`, or null for every other link. */
export function parseFileLink(href?: string): string | null {
  if (!href?.startsWith(FILE_LINK_PREFIX)) return null;
  return decoded(href.slice(FILE_LINK_PREFIX.length)) || null;
}
