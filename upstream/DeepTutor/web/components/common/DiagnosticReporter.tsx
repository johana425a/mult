"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

export interface DiagnosticReport {
  createdAt: string;
  url: string;
  path: string;
  sessionId: string;
  workspaceId: string;
  userAgent: string;
  viewport: string;
  description: string;
  consoleErrors: string[];
}

export function buildDiagnosticReport(input: {
  url?: string;
  userAgent?: string;
  viewport?: string;
  description?: string;
  consoleErrors?: string[];
  now?: Date;
}): DiagnosticReport {
  const url = input.url ?? "";
  let path = "";
  let sessionId = "";
  let workspaceId = "";
  try {
    const parsed = new URL(url);
    path = parsed.pathname;
    sessionId = parsed.pathname.match(/\/sessions\/([^/?#]+)/)?.[1] ?? "";
    workspaceId = parsed.searchParams.get("dt_workspace") ?? "";
  } catch {
    path = url;
  }
  return {
    createdAt: (input.now ?? new Date()).toISOString(),
    url,
    path,
    sessionId,
    workspaceId,
    userAgent: input.userAgent ?? "",
    viewport: input.viewport ?? "",
    description: (input.description ?? "").trim(),
    consoleErrors: (input.consoleErrors ?? []).slice(-20),
  };
}

export default function DiagnosticReporter() {
  const [open, setOpen] = useState(false);
  const [description, setDescription] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const record = (message: string) => {
      setErrors((current) => [...current.slice(-19), `${new Date().toISOString()} ${message}`]);
    };
    const onError = (event: ErrorEvent) => record(event.message || "window error");
    const onRejection = (event: PromiseRejectionEvent) =>
      record(String((event.reason as { message?: string } | undefined)?.message ?? event.reason));
    window.addEventListener("error", onError);
    window.addEventListener("unhandledrejection", onRejection);
    return () => {
      window.removeEventListener("error", onError);
      window.removeEventListener("unhandledrejection", onRejection);
    };
  }, []);

  const report = useMemo(
    () =>
      buildDiagnosticReport({
        url: typeof window === "undefined" ? "" : window.location.href,
        userAgent: typeof navigator === "undefined" ? "" : navigator.userAgent,
        viewport:
          typeof window === "undefined" ? "" : `${window.innerWidth}x${window.innerHeight}`,
        description,
        consoleErrors: errors,
      }),
    [description, errors],
  );

  const payload = useMemo(() => JSON.stringify(report, null, 2), [report]);

  const copy = useCallback(async () => {
    await navigator.clipboard.writeText(payload);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }, [payload]);

  const download = useCallback(() => {
    const blob = new Blob([payload], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `deepsteam-report-${Date.now()}.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }, [payload]);

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="fixed bottom-4 right-4 z-50 rounded-full border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-[12px] font-medium text-[var(--foreground)] shadow-lg hover:bg-[var(--accent)]"
      >
        报告问题
      </button>
      {open ? (
        <div className="fixed bottom-16 right-4 z-50 w-[360px] max-w-[calc(100vw-2rem)] rounded-xl border border-[var(--border)] bg-[var(--card)] p-3 shadow-2xl">
          <div className="mb-2 text-[13px] font-semibold">报告问题 / Report issue</div>
          <div className="mb-2 text-[11px] text-[var(--muted-foreground)]">
            自动附带当前页面、session、workspace、时间和浏览器错误。
          </div>
          <textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            rows={3}
            placeholder="发生了什么？期望什么？"
            className="mb-2 w-full rounded-md border border-[var(--border)] bg-transparent px-2 py-1 text-[12px]"
          />
          <div className="mb-2 max-h-24 overflow-auto rounded-md bg-[var(--muted)]/30 p-2 text-[11px] text-[var(--muted-foreground)]">
            <div>session: {report.sessionId || "(未进入会话)"}</div>
            <div>workspace: {report.workspaceId || "(无)"}</div>
            <div>errors: {report.consoleErrors.length}</div>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={copy}
              className="rounded-md bg-[var(--primary)] px-2.5 py-1 text-[12px] font-medium text-[var(--primary-foreground)]"
            >
              {copied ? "已复制" : "复制"}
            </button>
            <button
              type="button"
              onClick={download}
              className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px]"
            >
              下载 JSON
            </button>
          </div>
        </div>
      ) : null}
    </>
  );
}
