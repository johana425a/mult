"use client";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { activeWorkspaceId } from "@/lib/workspace-scope";
import type { ReadingRefreshOptions } from "@/context/ReadingContext";

/**
 * Bilibili account and subtitle controls of a video material.
 *
 * The desktop API owns every cookie; only public status reaches React. After
 * subtitles are imported, the open material is refreshed in place through the
 * reading provider, so the conversation, the composer draft and a streaming
 * reply stay mounted (no page reload). Every result is checked against the
 * material and workspace that started it, so a late answer after navigation,
 * timeout or sign-out is dropped.
 *
 * Same behaviour as integration/frontend/bilibili_controls.js, which
 * scripts/patch_video_settings.py embeds into older installed bundles.
 */

type Action = "login" | "logout" | "refresh";
type Status = { status: string; loginOpen?: boolean; profile?: { displayName?: string; avatarUrl?: string } };
type DesktopCall = (input?: unknown) => Promise<Status>;

interface DesktopBilibili {
  openBilibiliLogin?: DesktopCall;
  signOutBilibili?: DesktopCall;
  importBilibiliSubtitles?: DesktopCall;
  bilibiliSessionStatus?: () => Promise<Status>;
  onBilibiliSessionChanged?: (listener: () => void) => (() => void) | undefined;
}

interface ControlState {
  workspace: string | null | undefined;
  materialId: string;
  deadline: number;
  busy?: Action | "";
  check?: object | null;
  again?: boolean;
  reader?: AbortController | null;
}

const METHOD = {
  login: "openBilibiliLogin", logout: "signOutBilibili", refresh: "importBilibiliSubtitles",
} as const satisfies Record<Action, keyof DesktopBilibili>;
const LIMIT: Record<Action, number> = { refresh: 75000, login: 12000, logout: 30000 };
/** Build marker: scripts/patch_video_settings.py leaves a build that carries it unchanged. */
export const READING_CONTROLS_SOURCE = "deepsteam-reading-controls-v1";
/** How long the controls wait for a sign-in in the Bilibili window. */
export const BILIBILI_LOGIN_WINDOW_MS = 300000;

export async function bounded<T>(promise: Promise<T>, milliseconds: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([promise, new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new Error("REQUEST_TIMEOUT")), milliseconds);
    })]);
  } finally { clearTimeout(timer); }
}

const MESSAGES: Record<string, [string, string]> = {
  login_required: ["请先登录 B 站，再刷新字幕。", "Sign in to Bilibili to refresh subtitles."],
  login_opened: ["请在 B 站窗口完成登录，随后会自动刷新字幕。", "Finish signing in to refresh subtitles automatically."],
  login_closed: ["登录窗口已关闭，可重新打开。", "The sign-in window closed. You can open it again."],
  login_timeout: ["登录确认超时，请重新打开登录窗口。", "Sign-in timed out. Reopen the sign-in window."],
  session_mismatch: ["登录状态已变化，请重新刷新字幕。", "The session changed. Refresh subtitles again."],
  no_track: ["本视频没有可提取的字幕。", "No caption track is available for this video."],
  ready: ["字幕已更新。", "Subtitles updated."],
  reopen: ["字幕已保存。请重新打开这份视频资料查看。", "Subtitles saved. Reopen the video to view them."],
  busy: ["另一项账号或字幕操作正在进行，请稍后再试。", "Another account or subtitle operation is running. Try again shortly."],
  denied: ["请重新打开当前视频资料。", "Reopen this video material."],
  unavailable: ["请在 DeepSteam 桌面端打开此视频。", "Open this video in the DeepSteam desktop app."],
  request_failed: ["连接未完成，请重试。", "The request did not complete. Please retry."],
  signed_out: ["已退出当前 B 站账号。", "Signed out of Bilibili in DeepSteam."],
};

export function BilibiliSubtitleControls({ materialId, openMaterial }: {
  materialId: string;
  openMaterial: (materialId: string, options: ReadingRefreshOptions) => Promise<boolean>;
}) {
  const { i18n } = useTranslation();
  const zh = i18n.language.startsWith("zh");
  const label = (cn: string, en: string) => zh ? cn : en;
  const [account, setAccount] = useState<Status>({ status: "checking" });
  const [message, show] = useState("");
  const [pending, pendingUI] = useState<Action | "">("");
  const ref = useRef<ControlState | null>(null);
  const desktop = typeof window === "undefined" ? undefined
    : (window as unknown as { deepsteamDesktop?: DesktopBilibili }).deepsteamDesktop;
  const workspaceId = activeWorkspaceId();
  const current = (state: ControlState | null | undefined): state is ControlState => !!state && ref.current === state
    && state.materialId === materialId && state.workspace === workspaceId && workspaceId === activeWorkspaceId();

  async function action(kind: Action, state = ref.current) {
    if (!current(state) || state.busy) return;
    const method = desktop?.[METHOD[kind]];
    if (!method) { show("unavailable"); return; }
    state.busy = kind;
    // Discard checks started before this click: they can describe a closed
    // login window, or a session that has already been signed out. Ask for a
    // fresh result when this action completes, even if no change event fires.
    if (state.check) state.again = true;
    state.check = null;
    state.deadline = 0;
    pendingUI(kind);
    show("");
    try {
      const result = await bounded(kind === "refresh" ? method({ materialId, workspaceId }) : method(), LIMIT[kind]);
      if (!current(state)) return;
      if (result.status === "opened") {
        state.deadline = Date.now() + BILIBILI_LOGIN_WINDOW_MS;
        show("login_opened");
      } else if (result.status === "ready") {
        // The import is already saved. Refresh the open material in place; a
        // stalled reader must not keep these controls disabled or apply a
        // late response after timeout or navigation.
        let updated = false;
        const controller = state.reader = new AbortController();
        try {
          updated = await bounded(openMaterial(materialId, {
            refreshSignal: controller.signal, isCurrent: () => current(state),
          }), 20000);
        } catch { /* Show the reopen hint if the reader cannot refresh. */ }
        finally {
          controller.abort();
          state.reader = null;
        }
        if (current(state)) show(updated ? "ready" : "reopen");
      } else {
        if (["signed_out", "login_required"].includes(result.status)) setAccount({ status: "signed_out" });
        show(result.status || "request_failed");
      }
    } catch {
      if (current(state)) show("request_failed");
    } finally {
      if (current(state)) {
        state.busy = "";
        pendingUI("");
        if (state.deadline || state.again || kind === "logout") void check(state);
      }
    }
  }

  async function check(state: ControlState | null) {
    if (!current(state)) return;
    if (state.busy || state.check) { state.again = true; return; }
    if (!desktop?.bilibiliSessionStatus) { setAccount({ status: "unavailable" }); return; }
    state.again = false;
    const ticket = state.check = {};
    try {
      const result = await bounded(desktop.bilibiliSessionStatus(), 20000);
      if (!current(state) || ticket !== state.check || result.status === "signing_out") return;
      setAccount(result);
      if (!state.deadline) return;
      if (result.status === "signed_in") {
        state.deadline = 0;
        await action("refresh", state);
      } else if (result.loginOpen === false) {
        state.deadline = 0;
        show(result.status === "signed_out" ? "login_closed" : "request_failed");
      }
    } catch {
      if (current(state) && ticket === state.check) setAccount({ status: "request_failed" });
    } finally {
      if (current(state) && ticket === state.check) {
        state.check = null;
        if (state.again) void check(state);
      }
    }
  }

  useEffect(() => {
    const state: ControlState = ref.current = { workspace: workspaceId, materialId, deadline: 0 };
    const update = () => void check(state);
    show(""); pendingUI(""); setAccount({ status: "checking" });
    const unsubscribe = desktop?.onBilibiliSessionChanged?.(update);
    window.addEventListener("focus", update);
    const timer = setInterval(() => {
      if (!current(state) || !state.deadline) return;
      if (Date.now() >= state.deadline) {
        state.deadline = 0;
        show("login_timeout");
      } else update();
    }, 2500);
    update();
    return () => {
      ref.current = null;
      state.reader?.abort();
      clearInterval(timer);
      unsubscribe?.();
      window.removeEventListener("focus", update);
    };
    // The handlers check every result against ref.current, so the effect
    // restarts only per material, workspace and reader.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [materialId, workspaceId, desktop, openMaterial]);

  const status = MESSAGES[message]?.[zh ? 0 : 1] || "";
  const button = (id: string, text: string, click: () => void, disabled = false) => (
    <button data-testid={"bilibili-" + id} type="button" onClick={click} disabled={!!pending || disabled}
      className="shrink-0 whitespace-nowrap text-[var(--primary)] disabled:opacity-60">{text}</button>
  );
  const profile = account.profile || {};
  const signed = account.status === "signed_in";
  return <div data-testid="bilibili-account-controls" data-deepsteam-source={READING_CONTROLS_SOURCE} aria-live="polite" className="flex flex-wrap items-center gap-2 text-xs">
    {signed && <span data-testid="bilibili-signed-in" className="inline-flex items-center gap-2">
      {profile.avatarUrl && <img data-testid="bilibili-avatar" src={profile.avatarUrl} referrerPolicy="no-referrer" alt="" width={28} height={28} className="rounded-full" />}
      {profile.displayName || label("B 站已登录", "Signed in to Bilibili")}
    </span>}
    {signed
      ? button("signout", pending === "logout" ? label("正在退出…", "Signing out…") : label("退出登录", "Sign out"), () => void action("logout"))
      : button("signin", pending === "login" ? label("正在打开…", "Opening…") : message === "login_opened"
        ? label("显示登录窗口", "Show sign-in window") : label("登录 B 站", "Sign in to Bilibili"), () => void action("login"))}
    {account.status === "checking" && label("正在确认登录状态…", "Checking sign-in…")}
    {account.status === "request_failed" && button("retry", label("重新检查登录状态", "Check sign-in again"), () => void check(ref.current))}
    {button("refresh", pending === "refresh" ? label("正在刷新字幕…", "Refreshing subtitles…")
      : label("刷新 B 站字幕", "Refresh Bilibili subtitles"), () => void action("refresh"), message === "login_opened")}
    {status && <span>{status}</span>}
  </div>;
}
