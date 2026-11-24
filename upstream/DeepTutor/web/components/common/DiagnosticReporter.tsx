"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { readStoredActiveSessionId } from "@/context/app-shell-storage";

export interface ToolRun {
  name: string;
  count: number;
}

export function groupToolRuns(tools: string[]): ToolRun[] {
  const runs: ToolRun[] = [];
  for (const name of tools) {
    if (runs.length && runs[runs.length - 1].name === name) {
      runs[runs.length - 1].count += 1;
    } else {
      runs.push({ name, count: 1 });
    }
  }
  return runs;
}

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
  turnId?: string;
  turnStatus?: string;
  recentTools?: string[];
  recentToolRuns?: ToolRun[];
  questionContractRejections?: Array<Record<string, unknown>>;
  questionContractMetrics?: Record<string, unknown>;
}

export function buildDiagnosticReport(input: {
  url?: string;
  userAgent?: string;
  viewport?: string;
  description?: string;
  consoleErrors?: string[];
  turnId?: string;
  turnStatus?: string;
  recentTools?: string[];
  recentToolRuns?: ToolRun[];
  questionContractRejections?: Array<Record<string, unknown>>;
  questionContractMetrics?: Record<string, unknown>;
  storedSessionId?: string;
  now?: Date;
}): DiagnosticReport {
  const url = input.url ?? "";
  let path = "";
  let sessionId = "";
  let workspaceId = "";
  try {
    const parsed = new URL(url);
    path = parsed.pathname;
    sessionId =
      parsed.pathname.match(/\/(?:sessions|chat)\/([^/?#]+)/)?.[1] ??
      parsed.searchParams.get("session_id") ??
      parsed.searchParams.get("sessionId") ??
      "";
    workspaceId = parsed.searchParams.get("dt_workspace") ?? "";
  } catch {
    path = url;
  }
  return {
    createdAt: (input.now ?? new Date()).toISOString(),
    url,
    path,
    sessionId: sessionId || input.storedSessionId || "",
    workspaceId,
    userAgent: input.userAgent ?? "",
    viewport: input.viewport ?? "",
    description: (input.description ?? "").trim(),
    consoleErrors: (input.consoleErrors ?? []).slice(-20),
    turnId: input.turnId ?? "",
    turnStatus: input.turnStatus ?? "",
    recentTools: input.recentTools ?? [],
    recentToolRuns: input.recentToolRuns ?? groupToolRuns(input.recentTools ?? []),
    questionContractRejections: input.questionContractRejections ?? [],
    questionContractMetrics: input.questionContractMetrics ?? {},
  };
}

export default function DiagnosticReporter() {
  const [open, setOpen] = useState(false);
  const [description, setDescription] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [copied, setCopied] = useState(false);
  const [diagnostics, setDiagnostics] = useState<{
    turn_id: string;
    status: string;
    tools: string[];
    tool_runs: ToolRun[];
    rejections: Array<Record<string, unknown>>;
    metrics: Record<string, unknown>;
  }>({ turn_id: "", status: "", tools: [], tool_runs: [], rejections: [], metrics: {} });
  const [screenshot, setScreenshot] = useState("");
  const [uploadStatus, setUploadStatus] = useState("");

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

  useEffect(() => {
    if (!open) return;
    const sessionId =
      window.location.pathname.match(/\/(?:sessions|chat)\/([^/?#]+)/)?.[1] ??
      new URLSearchParams(window.location.search).get("session_id") ??
      new URLSearchParams(window.location.search).get("sessionId") ??
      readStoredActiveSessionId() ??
      "";
    if (!sessionId) return;
    const workspaceId = new URLSearchParams(window.location.search).get("dt_workspace") ?? "";
    const scope = workspaceId ? `?dt_workspace=${encodeURIComponent(workspaceId)}` : "";
    void fetch(`/api/sessions/${encodeURIComponent(sessionId)}/diagnostics${scope}`)
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (data) {
          setDiagnostics({
            turn_id: String(data.turn_id ?? ""),
            status: String(data.status ?? ""),
            tools: Array.isArray(data.tools) ? data.tools.map(String) : [],
            tool_runs: Array.isArray(data.tool_runs)
              ? data.tool_runs.map((run: { name?: unknown; count?: unknown }) => ({
                  name: String(run.name ?? ""),
                  count: Number(run.count ?? 1),
                }))
              : [],
            rejections: Array.isArray(data.question_contract_rejections)
              ? data.question_contract_rejections
              : [],
            metrics:
              data.question_contract_metrics &&
              typeof data.question_contract_metrics === "object"
                ? data.question_contract_metrics
                : {},
          });
        }
      })
      .catch(() => undefined);
  }, [open]);

  const report = useMemo(
    () =>
      buildDiagnosticReport({
        url: typeof window === "undefined" ? "" : window.location.href,
        userAgent: typeof navigator === "undefined" ? "" : navigator.userAgent,
        viewport:
          typeof window === "undefined" ? "" : `${window.innerWidth}x${window.innerHeight}`,
        description,
        consoleErrors: errors,
        turnId: diagnostics.turn_id,
        turnStatus: diagnostics.status,
        recentTools: diagnostics.tools,
        recentToolRuns: diagnostics.tool_runs,
        questionContractRejections: diagnostics.rejections,
        questionContractMetrics: diagnostics.metrics,
        storedSessionId: readStoredActiveSessionId() ?? "",
      }),
    [description, diagnostics, errors],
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

  const capture = useCallback(async () => {
    try {
      setUploadStatus("截图中…");
      const { domToPng } = await import("modern-screenshot");
      const dataUrl = await domToPng(document.body, {
        scale: 0.75,
        filter: (node) =>
          !(node instanceof Element) || !node.hasAttribute("data-diagnostic-ignore"),
      });
      setScreenshot(dataUrl);
      setUploadStatus("截图已附加");
    } catch (error) {
      try {
        const stream = await navigator.mediaDevices.getDisplayMedia({
          video: { displaySurface: "browser" },
          audio: false,
        });
        const video = document.createElement("video");
        video.srcObject = stream;
        await video.play();
        await new Promise((resolve) => window.setTimeout(resolve, 300));
        const canvas = document.createElement("canvas");
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext("2d")?.drawImage(video, 0, 0);
        stream.getTracks().forEach((track) => track.stop());
        setScreenshot(canvas.toDataURL("image/png"));
        setUploadStatus("截图已附加（窗口共享）");
      } catch {
        setUploadStatus(
          `截图失败：${error instanceof Error ? error.message : "unknown"}；可只上传文字报告`,
        );
      }
    }
  }, []);

  const upload = useCallback(async () => {
    const sessionId = report.sessionId;
    if (!report.description) {
      setUploadStatus("请先写一句发生了什么，再上传");
      return;
    }
    if (!sessionId) {
      setUploadStatus("当前不在会话页，无法上传");
      return;
    }
    setUploadStatus("上传中…");
    try {
      const workspaceId = report.workspaceId;
      const scope = workspaceId ? `?dt_workspace=${encodeURIComponent(workspaceId)}` : "";
      const response = await fetch(
        `/api/sessions/${encodeURIComponent(sessionId)}/diagnostics${scope}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...report, screenshot }),
        },
      );
      if (!response.ok) throw new Error(String(response.status));
      const data = await response.json();
      setUploadStatus(`已写入 ${data.report_path}`);
    } catch {
      setUploadStatus("上传失败，可复制或下载 JSON");
    }
  }, [report, screenshot]);

  return (
    <>
      <button
        type="button"
        data-diagnostic-ignore
        onClick={() => setOpen((value) => !value)}
        className="fixed bottom-3 right-3 z-50 rounded-full border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-[10px] font-medium leading-none text-[var(--muted-foreground)] shadow-md hover:bg-[var(--accent)] hover:text-[var(--foreground)]"
      >
        报告问题
      </button>
      {open ? (
        <div
          data-diagnostic-ignore
          className="fixed bottom-16 right-4 z-50 w-[380px] max-w-[calc(100vw-2rem)] rounded-xl border border-[var(--border)] bg-[var(--card)] p-3 shadow-2xl"
        >
          <div className="mb-2 text-[13px] font-semibold">报告问题 / Report issue</div>
          <div className="mb-2 text-[11px] text-[var(--muted-foreground)]">
            自动附带当前页面、session、workspace、turn、最近工具、时间和浏览器错误。
          </div>
          <textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            rows={3}
            placeholder="发生了什么？期望什么？"
            className="mb-2 w-full rounded-md border border-[var(--border)] bg-transparent px-2 py-1 text-[12px]"
          />
          <div className="mb-2 max-h-28 overflow-auto rounded-md bg-[var(--muted)]/30 p-2 text-[11px] text-[var(--muted-foreground)]">
            <div>session: {report.sessionId || "(未进入会话)"}</div>
            <div>workspace: {report.workspaceId || "(无)"}</div>
            <div>turn: {diagnostics.turn_id || "(无)"} {diagnostics.status}</div>
            <div>
              tools:{" "}
              {diagnostics.tool_runs
                .slice(0, 6)
                .map((run) => (run.count > 1 ? `${run.name} ×${run.count}` : run.name))
                .join(" → ") || "(无)"}
            </div>
            <div>errors: {report.consoleErrors.length}</div>
          </div>
          {screenshot ? (
            <div className="mb-2 text-[11px] text-[var(--muted-foreground)]">截图已附加</div>
          ) : null}
          <div className="flex flex-wrap gap-2">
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
            <button
              type="button"
              onClick={capture}
              className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px]"
            >
              截图
            </button>
            <button
              type="button"
              onClick={upload}
              className="rounded-md border border-[var(--border)] px-2.5 py-1 text-[12px]"
            >
              上传到本地
            </button>
          </div>
          {uploadStatus ? (
            <div className="mt-2 break-all text-[11px] text-[var(--muted-foreground)]">{uploadStatus}</div>
          ) : null}
        </div>
      ) : null}
    </>
  );
}
