import { apiFetch, apiUrl as baseApiUrl } from "@/lib/api";
import { withClientCache } from "@/lib/client-cache";

/**
 * Which knowledge bases there are.
 *
 * A module of its own because every page with a message box asks for the list,
 * while connecting, indexing and uploading (client.ts) belong to one page only
 * and would otherwise be loaded with each conversation (ADR 0023).
 */

export function inKnowledgeLibrary(): boolean {
  return (
    typeof window !== "undefined" &&
    /^\/knowledge-bases(?:\/|$)/.test(window.location.pathname)
  );
}

export function apiUrl(path: string): string {
  const url = baseApiUrl(path);
  return inKnowledgeLibrary() &&
    path.startsWith("/api/knowledge-bases") &&
    !path.includes("resource_library=")
    ? `${url}${url.includes("?") ? "&" : "?"}resource_library=true`
    : url;
}

export const KNOWLEDGE_CACHE_PREFIX = "knowledge:";

export interface KnowledgeBaseSummary {
  id?: string;
  name: string;
  is_default?: boolean;
  status?: string;
  path?: string;
  metadata?: Record<string, unknown>;
  progress?: Record<string, unknown>;
  statistics?: Record<string, unknown>;
  source?: "admin" | "user";
  assigned?: boolean;
  read_only?: boolean;
  provenance_label?: string;
  available?: boolean;
}

export async function listKnowledgeBases(options?: {
  force?: boolean;
  library?: boolean;
}) {
  return withClientCache<KnowledgeBaseSummary[]>(
    `${KNOWLEDGE_CACHE_PREFIX}list:${options?.library || inKnowledgeLibrary() ? "library" : "workspace"}`,
    async () => {
      const response = await apiFetch(
        apiUrl(
          options?.library
            ? "/api/knowledge-bases/list?resource_library=true"
            : "/api/knowledge-bases/list",
        ),
        {
          cache: "no-store",
        },
      );
      if (!response.ok) {
        throw new Error(
          await readErrorDetail(response, "Failed to list knowledge bases"),
        );
      }
      const data = await response.json();
      return Array.isArray(data)
        ? data
        : Array.isArray(data?.knowledge_bases)
          ? data.knowledge_bases
          : [];
    },
    {
      force: options?.force,
    },
  );
}

export async function readErrorDetail(
  res: Response,
  fallback: string,
): Promise<string> {
  try {
    const body = await res.json();
    if (body?.detail) return String(body.detail);
  } catch {
    // body wasn't JSON; fall through
  }
  return fallback;
}
