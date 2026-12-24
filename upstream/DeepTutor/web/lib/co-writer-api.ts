import { apiFetch, apiUrl } from "@/lib/api";
import { scopedUrl } from "@/lib/workspace-scope";

const BASE = "/api";

export interface CoWriterDocumentSummary {
  id: string;
  title: string;
  created_at: number;
  updated_at: number;
  preview: string;
}

export interface CoWriterDocument {
  id: string;
  title: string;
  content: string;
  created_at: number;
  updated_at: number;
  revision?: string;
}

export interface CoWriterUpdateOptions {
  workspaceId?: string;
  expectedRevision?: string;
  conflictTitle?: string;
}

// Queued saves and page cleanup can run after the URL has changed.
function documentUrl(path: string, workspaceId?: string) {
  return apiUrl(workspaceId === undefined ? path : scopedUrl(path, workspaceId));
}

/**
 * The server names a draft without a heading "Untitled draft", in English, and
 * recognises that name later. The page has its own word for it, so a draft
 * without a name arrives here with an empty title.
 */
function withoutDefaultTitle<T extends { title: string }>(document: T): T {
  return document?.title === "Untitled draft"
    ? { ...document, title: "" }
    : document;
}

async function jsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(
      `Request failed (${res.status}): ${text || res.statusText}`,
    );
  }
  return res.json() as Promise<T>;
}

export async function listCoWriterDocuments(): Promise<
  CoWriterDocumentSummary[]
> {
  const res = await apiFetch(apiUrl(`${BASE}/documents`), {
    cache: "no-store",
  });
  const data = await jsonOrThrow<{ documents: CoWriterDocumentSummary[] }>(res);
  return Array.isArray(data?.documents)
    ? data.documents.map(withoutDefaultTitle)
    : [];
}

export async function createCoWriterDocument(
  payload?: { title?: string | null; content?: string },
  workspaceId?: string,
): Promise<CoWriterDocument> {
  const res = await apiFetch(documentUrl(`${BASE}/documents`, workspaceId), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: payload?.title ?? null,
      content: payload?.content ?? "",
    }),
  });
  return withoutDefaultTitle(await jsonOrThrow<CoWriterDocument>(res));
}

export async function getCoWriterDocument(
  docId: string,
  workspaceId?: string,
): Promise<CoWriterDocument> {
  const res = await apiFetch(
    documentUrl(`${BASE}/documents/${encodeURIComponent(docId)}`, workspaceId),
    {
      cache: "no-store",
    },
  );
  return withoutDefaultTitle(await jsonOrThrow<CoWriterDocument>(res));
}

export async function updateCoWriterDocument(
  docId: string,
  payload: { title?: string | null; content?: string | null },
  options: CoWriterUpdateOptions = {},
): Promise<CoWriterDocument> {
  const res = await apiFetch(
    documentUrl(`${BASE}/documents/${encodeURIComponent(docId)}`, options.workspaceId),
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: payload.title ?? null,
        content: payload.content ?? null,
        expected_revision: options.expectedRevision,
        conflict_title: options.conflictTitle,
      }),
    },
  );
  return withoutDefaultTitle(await jsonOrThrow<CoWriterDocument>(res));
}

export async function deleteCoWriterDocument(docId: string): Promise<boolean> {
  const res = await apiFetch(
    apiUrl(`${BASE}/documents/${encodeURIComponent(docId)}`),
    {
      method: "DELETE",
    },
  );
  const data = await jsonOrThrow<{ deleted: boolean }>(res);
  return Boolean(data?.deleted);
}

export async function importCoWriterDocx(
  file: File,
): Promise<CoWriterDocument> {
  const body = new FormData();
  body.append("file", file);
  const res = await apiFetch(apiUrl(`${BASE}/documents/import/docx`), {
    method: "POST",
    body,
  });
  return withoutDefaultTitle(await jsonOrThrow<CoWriterDocument>(res));
}

export async function exportCoWriterDocx(payload: {
  title: string;
  content: string;
}): Promise<Blob> {
  const res = await apiFetch(apiUrl(`${BASE}/documents/export/docx`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: payload.title ?? "",
      content: payload.content ?? "",
    }),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(
      `Request failed (${res.status}): ${text || res.statusText}`,
    );
  }
  return res.blob();
}
