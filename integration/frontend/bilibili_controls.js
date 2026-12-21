// DeepSteam renderer for the packaged Reading provider (React v, JSX a).
// The expected desktop API owns all cookies. Only public status reaches React.
function H({materialId, openMaterial}) {
  const {i18n} = (0,x.Bd)();
  const zh = i18n.language.startsWith("zh");
  const label = (cn,en) => zh ? cn : en;
  const [account, setAccount] = v.useState({status:"checking"});
  const [message, show] = v.useState("");
  const [pending, pendingUI] = v.useState("");
  const ref = v.useRef(null);
  const desktop = window.deepsteamDesktop;
  const workspaceId = (0,I.jZ)();
  const current = state => !!state && ref.current === state && state.materialId === materialId
    && state.workspace === workspaceId && workspaceId === (0,I.jZ)();

  async function action(kind, state = ref.current) {
    if (!current(state) || state.busy) return;
    const method = desktop?.[{
      login:"openBilibiliLogin", logout:"signOutBilibili", refresh:"importBilibiliSubtitles"
    }[kind]];
    if (!method) return show("unavailable");
    state.busy = kind;
    // Discard checks started before this click. They can describe a closed
    // login window, or a session that has already been signed out.
    // Ask for a fresh result when this action completes, even if refreshing
    // captions has no sign-in deadline and no session change event fires.
    if (state.check) state.again = true;
    state.check = null;
    state.deadline = 0;
    pendingUI(kind);
    show("");
    try {
      const result = await F(kind === "refresh" ? method({materialId,workspaceId}) : method(),
        {refresh:75000, login:12000, logout:30000}[kind]);
      if (!current(state)) return;
      if (result.status === "opened") {
        state.deadline = Date.now() + 300000;
        show("login_opened");
      } else if (result.status === "ready") {
        // Keep the conversation, input draft and streaming socket mounted.
        // The import is already saved. A stalled reader must not keep these
        // controls disabled or apply a late response after timeout/navigation.
        let updated = false;
        const controller = state.reader = new AbortController();
        try {
          updated = await F(openMaterial(materialId, {
            refreshSignal: controller.signal, isCurrent: () => current(state)
          }), 20000);
        }
        catch { /* Show the reopen hint if the reader cannot refresh. */ }
        finally {
          controller.abort();
          state.reader = null;
        }
        if (current(state)) show(updated ? "ready" : "reopen");
      } else {
        if (["signed_out","login_required"].includes(result.status)) setAccount({status:"signed_out"});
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

  async function check(state) {
    if (!current(state)) return;
    if (state.busy || state.check) { state.again = true; return; }
    if (!desktop?.bilibiliSessionStatus) return setAccount({status:"unavailable"});
    state.again = false;
    const ticket = state.check = {};
    try {
      const result = await F(desktop.bilibiliSessionStatus(), 20000);
      if (!current(state) || ticket !== state.check || result.status === "signing_out") return;
      setAccount(result);
      if (!state.deadline) return;
      if (result.status === "signed_in") {
        state.deadline = 0;
        await action("refresh",state);
      } else if (result.loginOpen === false) {
        state.deadline = 0;
        show(result.status === "signed_out" ? "login_closed" : "request_failed");
      }
    } catch {
      if (current(state) && ticket === state.check) setAccount({status:"request_failed"});
    } finally {
      if (current(state) && ticket === state.check) {
        state.check = null;
        if (state.again) void check(state);
      }
    }
  }

  v.useEffect(() => {
    const state = ref.current = {workspace:workspaceId,materialId,deadline:0};
    const update = () => void check(state);
    show(""); pendingUI(""); setAccount({status:"checking"});
    const unsubscribe = desktop?.onBilibiliSessionChanged?.(update);
    window.addEventListener("focus",update);
    const timer = setInterval(() => {
      if (!current(state) || !state.deadline) return;
      if (Date.now() >= state.deadline) {
        state.deadline = 0;
        show("login_timeout");
      } else update();
    },2500);
    update();
    return () => {
      ref.current = null;
      state.reader?.abort();
      clearInterval(timer);
      unsubscribe?.();
      window.removeEventListener("focus",update);
    };
  },[materialId,workspaceId,desktop,openMaterial]);

  const status = {
    login_required:label("请先登录 B 站，再刷新字幕。","Sign in to Bilibili to refresh subtitles."),
    login_opened:label("请在 B 站窗口完成登录，随后会自动刷新字幕。","Finish signing in to refresh subtitles automatically."),
    login_closed:label("登录窗口已关闭，可重新打开。","The sign-in window closed. You can open it again."),
    login_timeout:label("登录确认超时，请重新打开登录窗口。","Sign-in timed out. Reopen the sign-in window."),
    session_mismatch:label("登录状态已变化，请重新刷新字幕。","The session changed. Refresh subtitles again."),
    no_track:label("本视频没有可提取的字幕。","No caption track is available for this video."),
    ready:label("字幕已更新。","Subtitles updated."),
    reopen:label("字幕已保存。请重新打开这份视频资料查看。","Subtitles saved. Reopen the video to view them."),
    busy:label("另一项账号或字幕操作正在进行，请稍后再试。","Another account or subtitle operation is running. Try again shortly."),
    denied:label("请重新打开当前视频资料。","Reopen this video material."),
    unavailable:label("请在 DeepSteam 桌面端打开此视频。","Open this video in the DeepSteam desktop app."),
    request_failed:label("连接未完成，请重试。","The request did not complete. Please retry."),
    signed_out:label("已退出当前 B 站账号。","Signed out of Bilibili in DeepSteam.")
  }[message];
  const button = (id, text, click, disabled=false) => a.jsx("button", {
    "data-testid":"bilibili-"+id,type:"button",onClick:click,disabled:!!pending || disabled,
    className:"shrink-0 whitespace-nowrap text-[var(--primary)] disabled:opacity-60",children:text
  });
  const profile = account.profile || {};
  const signed = account.status === "signed_in";
  return a.jsxs("div",{"data-testid":"bilibili-account-controls","aria-live":"polite",
    className:"flex flex-wrap items-center gap-2 text-xs",children:[
      signed && a.jsxs("span",{"data-testid":"bilibili-signed-in",className:"inline-flex items-center gap-2",children:[
        profile.avatarUrl && a.jsx("img",{"data-testid":"bilibili-avatar",src:profile.avatarUrl,referrerPolicy:"no-referrer",
          alt:"",width:28,height:28,className:"rounded-full"}),
        profile.displayName || label("B 站已登录","Signed in to Bilibili")]}),
      signed ? button("signout",pending==="logout"?label("正在退出…","Signing out…"):label("退出登录","Sign out"),()=>void action("logout"))
        : button("signin",pending==="login"?label("正在打开…","Opening…"):message==="login_opened"?
          label("显示登录窗口","Show sign-in window"):label("登录 B 站","Sign in to Bilibili"),()=>void action("login")),
      account.status==="checking" && label("正在确认登录状态…","Checking sign-in…"),
      account.status==="request_failed" && button("retry",label("重新检查登录状态","Check sign-in again"),()=>void check(ref.current)),
      button("refresh",pending==="refresh"?label("正在刷新字幕…","Refreshing subtitles…"):
        label("刷新 B 站字幕","Refresh Bilibili subtitles"),()=>void action("refresh"),message==="login_opened"),
      status && a.jsx("span",{children:status})
    ]});
}
