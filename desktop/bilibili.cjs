'use strict';

// DeepSteam-owned session bridge. Only caption text crosses into the reading
// store; account cookies never enter the renderer, Python, a model or a log.
// The verified account's display name/avatar may be shown in this local UI.
const MAX_BYTES = 4 * 1024 * 1024;
// Bilibili answers a web SMS request from a number that is not yet bound with
// "请下载最新版本哔哩哔哩App完成注册或继续登录" and refuses to send a code. That
// message is Bilibili's own policy (it also appears in Chrome/Edge), but inside
// this window it reads like a DeepSteam defect. Explain it in place, without
// touching Bilibili's form: the two paths that do work stay usable.
const LOGIN_SMS_HINT = '请下载最新版本哔哩哔哩';
const LOGIN_SMS_HINT_SCRIPT = `(() => {
  if (window.__deepsteamBilibiliSmsHint) return false;
  window.__deepsteamBilibiliSmsHint = true;
  const ID = 'deepsteam-bilibili-sms-hint';
  const NEEDLE = ${JSON.stringify(LOGIN_SMS_HINT)};
  let timer;
  let shown = false;
  let observer = null;
  const show = () => {
    shown = true;
    if (observer) { observer.disconnect(); observer = null; }
    if (!document.body || document.getElementById(ID)) return;
    const box = document.createElement('div');
    box.id = ID;
    box.setAttribute('role', 'note');
    box.style.cssText = 'position:fixed;left:16px;bottom:16px;z-index:2147483647;max-width:430px;'
      + 'padding:11px 36px 11px 14px;border-radius:10px;background:#1f1e1b;color:#f2e8d5;'
      + 'font:13px/1.65 system-ui,"Microsoft YaHei",sans-serif;text-align:left;'
      + 'box-shadow:0 8px 28px rgba(0,0,0,.38);border:1px solid #4a4034;pointer-events:auto;';
    box.textContent = 'B站提示需要使用 App。请尝试用哔哩哔哩 App 扫码，或切换到密码登录。';
    const close = document.createElement('button');
    close.type = 'button';
    close.textContent = '\\u00d7';
    close.title = '关闭提示';
    close.setAttribute('aria-label', '关闭提示');
    close.style.cssText = 'position:absolute;right:6px;top:4px;width:26px;height:26px;border:0;'
      + 'background:transparent;color:#c9bda6;font:20px/1 system-ui;cursor:pointer;';
    close.addEventListener('click', () => box.remove());
    box.appendChild(close);
    document.body.appendChild(box);
  };
  const scan = () => {
    if (shown) return;
    timer = undefined;
    const text = document.body ? document.body.innerText : '';
    if (text && text.indexOf(NEEDLE) >= 0) show();
  };
  observer = new MutationObserver(() => { if (!timer) timer = setTimeout(scan, 400); });
  observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
  scan();
  return true;
})()`;
function allowedUrl(value, suffix) {
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    return url.protocol === 'https:' && !url.username && !url.password && (!url.port || url.port === '443')
      && (host === suffix || host.endsWith('.' + suffix));
  } catch { return false; }
}
async function boundedJson(response) {
  if (!response.ok) throw new Error('CAPTION_REQUEST_FAILED');
  if (Number(response.headers.get('content-length') || 0) > MAX_BYTES) throw new Error('CAPTION_TOO_LARGE');
  const reader = response.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BYTES) { await reader.cancel(); throw new Error('CAPTION_TOO_LARGE'); }
      chunks.push(Buffer.from(value));
    }
  } finally { reader.releaseLock(); }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}
function pickSubtitle(player) {
  const rows = player?.subtitle?.subtitles;
  if (!Array.isArray(rows)) return null;
  const candidates = rows.filter(row => typeof row?.subtitle_url === 'string' && row.subtitle_url.trim());
  return candidates.find(row => /^((ai-)?zh)(-|$)/i.test(row.lan || '')) || candidates[0] || null;
}
function publicProfile(data) {
  const avatar = typeof data?.face === 'string' ? data.face.replace(/^http:/, 'https:') : '';
  return { displayName: typeof data?.uname === 'string' ? data.uname.slice(0, 80) : '',
    avatarUrl: allowedUrl(avatar, 'hdslb.com') ? avatar : '' };
}
const LOGIN_URL = 'https://passport.bilibili.com/login';
const AUTH_COOKIES = new Set(['SESSDATA', 'DedeUserID', 'bili_jct']);
function createBilibiliBridge({ BrowserWindow, getWindow, getSession, authorize, serviceRequest,
  diagnostic = () => {}, onAccountChange = () => {} }) {
  let loginWindow = null;
  const imports = new Map();
  let statusRequest = null;
  let statusResult = null;
  let sessionEpoch = 0;
  let signingOut = false;
  let observedCookies = null;
  let pending = null;
  const listeners = new Set();
  const notify = () => {
    clearTimeout(pending);
    if (!signingOut) for (const callback of listeners) callback();
  };
  const refreshPlayer = () => {
    try { onAccountChange(); }
    catch { diagnostic('player_refresh_failed'); }
  };
  function invalidate() {
    sessionEpoch += 1;
    statusRequest?.controller.abort();
    statusRequest = null;
    statusResult = null;
    for (const controller of imports.values()) controller.abort();
    imports.clear();
  }
  function changed(_event, cookie) {
    const domain = String(cookie?.domain || '').replace(/^\./, '').toLowerCase();
    if (domain !== 'bilibili.com' && !domain.endsWith('.bilibili.com')) return;
    if (!AUTH_COOKIES.has(cookie?.name)) return;
    invalidate();
    clearTimeout(pending);
    if (!signingOut) pending = setTimeout(notify, 300);
  }
  function observeSessionChanges(callback) {
    listeners.add(callback);
    if (!observedCookies) {
      observedCookies = getSession().cookies;
      observedCookies.on('changed', changed);
    }
    return () => {
      listeners.delete(callback);
      if (!listeners.size && observedCookies) {
        clearTimeout(pending);
        observedCookies.removeListener('changed', changed);
        observedCookies = null;
      }
    };
  }
  // Electron's Chromium network service rejects a manually supplied Referer
  // header here (ERR_BLOCKED_BY_CLIENT). Keep cookies in the owned session and
  // use the API without that forbidden header; do not weaken browser security.
  const apiHeaders = { Accept: 'application/json', 'User-Agent': 'DeepSteam/ImmersiveReading' };
  async function sessionStatus(event, retry = true) {
    if (!authorize(event)) return { status: 'denied' };
    if (signingOut) return { status: 'signing_out' };
    const epoch = sessionEpoch;
    const visibleStatus = result => ({ ...result, loginOpen: !!loginWindow && !loginWindow.isDestroyed() });
    // Focus, the renderer and the login window can all check the same session.
    // Never reuse a result across an account change, even during sign-out.
    if (statusResult && Date.now() < statusResult.until) return visibleStatus(statusResult.value);
    if (!statusRequest) {
      const controller = new AbortController();
      const request = Promise.resolve().then(async () => {
        try {
          const response = await getSession().fetch('https://api.bilibili.com/x/web-interface/nav', {
            credentials: 'include', headers: apiHeaders, cache: 'no-store', redirect: 'error',
            signal: AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]) });
          const body = await boundedJson(response);
          diagnostic('account_response', { http_status: response.status, api_code: Number.isFinite(body.code) ? body.code : null });
          if (body.code === 0 && body.data?.isLogin === true) return { status: 'signed_in', profile: publicProfile(body.data) };
          if (body.code === -101 || (body.code === 0 && body.data?.isLogin === false)) return { status: 'signed_out' };
          return { status: 'request_failed' };
        } catch (error) {
          if (!controller.signal.aborted) diagnostic('account_failed', { error_kind: ['AbortError', 'TimeoutError', 'TypeError'].includes(error?.name) ? error.name : 'NetworkError' });
          return { status: 'request_failed' };
        }
        finally { if (statusRequest?.request === request) statusRequest = null; }
      });
      statusRequest = { request, controller };
    }
    const result = await statusRequest.request;
    if (!authorize(event)) return { status: 'denied' };
    if (epoch !== sessionEpoch) return retry ? sessionStatus(event, false) : visibleStatus({ status: 'request_failed' });
    if (result.status !== 'request_failed') statusResult = { value: result, until: Date.now() + 1500 };
    return visibleStatus(result);
  }
  function closeLogin() {
    // A remote beforeunload handler must not retain a login window during
    // sign-out, application shutdown or a change of the owning document.
    if (loginWindow && !loginWindow.isDestroyed()) loginWindow.destroy();
  }
  async function openLogin(event) {
    if (!authorize(event)) return { status: 'denied' };
    if (signingOut) return { status: 'busy' };
    if (loginWindow && !loginWindow.isDestroyed()) {
      if (loginWindow.isMinimized()) loginWindow.restore();
      loginWindow.show();
      loginWindow.focus();
      return { status: 'opened' };
    }
    const parent = getWindow();
    statusResult = null;
    loginWindow = new BrowserWindow({ width: 1040, height: 760, title: 'B站登录 - DeepSteam',
      parent, show: true, autoHideMenuBar: true,
      webPreferences: { session: getSession(), sandbox: true, contextIsolation: true,
        nodeIntegration: false, webSecurity: true, allowRunningInsecureContent: false } });
    const ownedWindow = loginWindow;
    const contents = ownedWindow.webContents;
    const active = () => loginWindow === ownedWindow && !ownedWindow.isDestroyed() && !signingOut;
    let checking = false;
    let loadTimeout;
    let failed = false;
    const checkLogin = async () => {
      if (checking || !active()) return;
      checking = true;
      try {
        const result = await sessionStatus(event);
        if (!active()) return;
        if (result.status === 'denied') return closeLogin();
        if (result.status === 'signed_in') {
          const epoch = sessionEpoch;
          try { await getSession().cookies.flushStore(); }
          catch { diagnostic('login_persistence_failed'); }
          if (!active() || !authorize(event) || sessionEpoch !== epoch) return;
          diagnostic('login_verified');
          closeLogin();
          refreshPlayer();
        }
      } catch { diagnostic('login_check_failed'); }
      finally { checking = false; }
    };
    const showFailure = () => {
      if (!active() || failed) return;
      clearTimeout(loadTimeout);
      failed = true;
      const html = '<!doctype html><meta charset="utf-8"><title>B站登录</title><body style="font:18px system-ui;background:#181714;color:#eee;padding:48px"><h2>B站登录页面连接未完成</h2><p>可以重试。已经完成扫码时，软件仍会继续确认登录状态。</p><p><a style="color:#e4b976" href="https://passport.bilibili.com/login">重新加载 B站登录页</a></p></body>';
      void ownedWindow.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html)).catch(() => {});
      notify();
    };
    const armTimeout = () => {
      clearTimeout(loadTimeout);
      failed = false;
      loadTimeout = setTimeout(() => {
        if (!active()) return;
        diagnostic('login_load_timeout');
        contents.stop();
        showFailure();
      }, 30000);
      loadTimeout.unref?.();
    };
    const loadLogin = url => {
      armTimeout();
      void ownedWindow.loadURL(url).catch(error => {
        if (error?.errno !== -3 && error?.code !== 'ERR_ABORTED') showFailure();
      });
    };
    const poll = setInterval(() => { void checkLogin(); }, 2500);
    poll.unref?.();
    const lifetime = setTimeout(() => {
      if (active()) { diagnostic('login_timeout'); closeLogin(); }
    }, 300000);
    lifetime.unref?.();
    contents.setWindowOpenHandler(({ url }) => {
      if (active() && allowedUrl(url, 'bilibili.com')) loadLogin(url);
      return { action: 'deny' };
    });
    const guardNavigation = (navigation, url, _inPlace, main) => {
      if (main === false || navigation.isMainFrame === false) return;
      if (!allowedUrl(navigation.url || url, 'bilibili.com')) return navigation.preventDefault();
      armTimeout();
    };
    contents.on('will-navigate', guardNavigation);
    contents.on('will-redirect', guardNavigation);
    contents.on('did-finish-load', () => {
      clearTimeout(loadTimeout);
      void checkLogin();
    });
    // Only the official login page gets the explanation; the local failure page
    // already says what to retry.
    ownedWindow.webContents.on('dom-ready', () => {
      const current = ownedWindow.webContents.getURL();
      if (!current.startsWith('https://passport.bilibili.com/')) return;
      void ownedWindow.webContents.executeJavaScript(LOGIN_SMS_HINT_SCRIPT, true).catch(() => {});
    });
    contents.on('did-fail-load', (_event, code, _description, _url, main) => {
      if (!main || code === -3 || !active() || failed) return;
      diagnostic('login_page_failed', { net_code: Number.isInteger(code) ? code : 0 });
      showFailure();
    });
    const ownerNavigated = (_event, _url, inPlace, main) => {
      if (main && !inPlace && active()) closeLogin();
    };
    parent.webContents.on('did-start-navigation', ownerNavigated);
    parent.once('hide', closeLogin);
    ownedWindow.on('closed', () => {
      clearTimeout(loadTimeout); clearTimeout(lifetime); clearInterval(poll);
      parent.webContents?.removeListener('did-start-navigation', ownerNavigated);
      parent.removeListener('hide', closeLogin);
      if (loginWindow !== ownedWindow) return;
      loginWindow = null;
      notify();
    });
    diagnostic('login_opened');
    // Do not hold the UI's login request until every external page resource has
    // loaded. Account verification is independent and finishes the login flow.
    loadLogin(LOGIN_URL);
    return { status: 'opened' };
  }
  async function signOut(event) {
    if (!authorize(event)) return { status: 'denied' };
    if (signingOut) return { status: 'busy' };
    signingOut = true;
    invalidate();
    try {
      closeLogin();
      const ownedSession = getSession();
      const cookies = await ownedSession.cookies.get({ domain: 'bilibili.com' });
      for (const cookie of cookies) {
        const domain = String(cookie.domain || '').replace(/^\./, '').toLowerCase();
        if (domain !== 'bilibili.com' && !domain.endsWith('.bilibili.com')) continue;
        const url = (cookie.secure ? 'https://' : 'http://') + domain + (cookie.path || '/');
        await ownedSession.cookies.remove(url, cookie.name);
      }
      await ownedSession.cookies.flushStore();
      const remaining = await ownedSession.cookies.get({ domain: 'bilibili.com' });
      if (remaining.some(c => AUTH_COOKIES.has(c.name))) throw new Error('SIGNOUT_INCOMPLETE');
      diagnostic('signed_out');
      refreshPlayer();
      return { status: 'signed_out' };
    } catch { diagnostic('signout_failed'); return { status: 'request_failed' }; }
    finally { signingOut = false; invalidate(); notify(); }
  }
  async function importSubtitles(event, options) {
    if (!authorize(event) || !options || !/^[0-9a-f]{16}$/.test(options.materialId || '')
        || !/^(?:ws_[0-9a-f]{32})?$/.test(options.workspaceId || '')) return { status: 'denied' };
    const key = (options.workspaceId || '') + '/' + options.materialId;
    if (signingOut || imports.has(key) || imports.size >= 4) return { status: 'busy' };
    const controller = new AbortController();
    const stale = () => !authorize(event) ? { status: 'denied' }
      : controller.signal.aborted ? { status: 'session_mismatch' } : null;
    const signal = () => AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    imports.set(key, controller);
    let step = 'source';
    try {
      const query = new URLSearchParams({ dt_workspace: options.workspaceId || '' });
      const source = await serviceRequest(`/api/contest/internal/bilibili-source/${options.materialId}?${query}`,
        { signal: controller.signal });
      const sourceError = stale();
      if (sourceError) return sourceError;
      diagnostic('source_ready');
      const params = new URLSearchParams({ bvid: source.bvid, cid: String(source.cid) });
      const ownedSession = getSession();
      const headers = apiHeaders;
      step = 'player';
      const response = await ownedSession.fetch(`https://api.bilibili.com/x/player/wbi/v2?${params}`,
        { credentials: 'include', headers, cache: 'no-store', redirect: 'error', signal: signal() });
      diagnostic('player_response', { http_status: response.status });
      const payload = await boundedJson(response);
      const playerError = stale();
      if (playerError) return playerError;
      diagnostic('player_data', { api_code: Number.isFinite(payload.code) ? payload.code : null,
        login_required: payload.data?.need_login_subtitle === true,
        track_count: Array.isArray(payload.data?.subtitle?.subtitles) ? payload.data.subtitle.subtitles.length : 0 });
      const track = pickSubtitle(payload.data);
      if (payload.code === -101 || (payload.code === 0 && !track && payload.data?.need_login_subtitle)) {
        const account = await sessionStatus(event);
        const accountError = stale();
        if (accountError) return accountError;
        // A failed API call or a player/account mismatch is not proof of logout.
        if (account.status === 'signed_out') return { status: 'login_required' };
        return { status: account.status === 'signed_in' ? 'session_mismatch' : account.status };
      }
      if (payload.code !== 0 || !payload.data) return { status: 'request_failed' };
      if (!track) return { status: 'no_track' };
      const subtitleUrl = track.subtitle_url.trim().replace(/^\/\//, 'https://');
      if (!allowedUrl(subtitleUrl, 'hdslb.com')) return { status: 'request_failed' };
      step = 'captions';
      const captions = await boundedJson(await ownedSession.fetch(subtitleUrl, {
        credentials: 'omit', redirect: 'error', cache: 'no-store', headers: { Accept: 'application/json' },
        signal: signal() }));
      const captionError = stale();
      if (captionError) return captionError;
      if (!Array.isArray(captions.body)) return { status: 'request_failed' };
      if (!captions.body.length) return { status: 'no_track' };
      diagnostic('captions_ready', { cue_count: captions.body.length });
      step = 'store';
      const result = await serviceRequest(`/api/contest/internal/bilibili-subtitles/${options.materialId}?${query}`,
        { method: 'POST', signal: controller.signal,
          body: { proof: source.proof, language: track.lan || '', cues: captions.body } });
      return stale() || { status: 'ready', segments: result.segments, language: result.language };
    } catch {
      const interrupted = stale();
      if (interrupted) return interrupted;
      diagnostic('caption_failed', { step });
      return { status: 'request_failed' };
    } finally {
      if (imports.get(key) === controller) imports.delete(key);
    }
  }
  return { openLogin, signOut, importSubtitles, sessionStatus, observeSessionChanges };
}
module.exports = { allowedUrl, boundedJson, pickSubtitle, publicProfile, createBilibiliBridge,
  LOGIN_SMS_HINT, LOGIN_SMS_HINT_SCRIPT };
