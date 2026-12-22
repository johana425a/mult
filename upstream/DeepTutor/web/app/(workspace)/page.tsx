import { redirect } from "next/navigation";

/**
 * The workspace root has one destination: the Today plan (ADR 0020).
 * `next.config.js` redirects `/` before routing, so this page is only a
 * fallback — it stays so links to `/` still resolve to a real page.
 */
export default function WorkspaceRootPage() {
  redirect("/today");
}
