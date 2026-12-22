/** Sections whose second path segment is a page of its own. */
const NESTED = new Set(["learning", "space", "memory"]);

/**
 * The page a path belongs to, for deciding when the content area fades.
 *
 * Record ids are left out on purpose: a new chat, study session or notebook
 * replaces its own address once it has an id, often while an answer streams,
 * and the page must not blink then.
 */
export function appView(pathname: string | null): string {
  const [section = "", page = ""] = (pathname ?? "").split("/").filter(Boolean);
  return NESTED.has(section) && page ? `${section}/${page}` : section;
}
