import { Loader2 } from "lucide-react";

/** Holds a preview pane while its renderer is being fetched.
 *
 * Every `dynamic()` needs a `loading` of its own. Without one the wait reaches
 * the route's <Suspense>, and the whole page goes blank until the file is here.
 */
export default function PreviewLoading() {
  return (
    <div className="flex h-full w-full items-center justify-center bg-[var(--background)]">
      <Loader2 className="h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
    </div>
  );
}
