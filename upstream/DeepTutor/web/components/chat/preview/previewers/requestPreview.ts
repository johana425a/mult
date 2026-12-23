import { apiFetch } from "@/lib/api";
import { browserBaseUrl, isSameApplicationOrigin } from "@/lib/deepsteam-transport";
import { activeWorkspaceId, scopedUrl } from "@/lib/workspace-scope";

const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;

/**
 * Asks the service for a file as a PDF or as plain text. A blob or data URL
 * belongs to a file that has no address yet, so it is sent directly; a served
 * file is found by the service from its own allowlisted URL.
 */
export async function requestPreview(
  as: "pdf" | "text",
  url: string,
  filename: string,
  signal: AbortSignal,
): Promise<Response> {
  const endpoint = `/api/file-preview/${as}`;
  if (url.startsWith("blob:") || url.startsWith("data:")) {
    const file = await apiFetch(url, { signal });
    if (!file.ok) throw new Error("Preview source unavailable");
    const content = await file.blob();
    if (!content.size || content.size > MAX_UPLOAD_BYTES) {
      throw new Error("Preview source too large");
    }
    const form = new FormData();
    form.append("file", content, filename);
    return apiFetch(scopedUrl(endpoint), { method: "POST", body: form, signal });
  }
  const source = new URL(url, browserBaseUrl());
  if (!isSameApplicationOrigin(source)) throw new Error("Preview source is not local");
  const workspaceId =
    source.searchParams.get("dt_workspace") ??
    source.searchParams.get("workspace") ??
    activeWorkspaceId();
  const path = encodeURIComponent(`${source.pathname}${source.search}`);
  return apiFetch(scopedUrl(`${endpoint}?source=${path}`, workspaceId), {
    signal,
    cache: "no-store",
  });
}
