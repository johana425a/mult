'use strict';
const { contextBridge, ipcRenderer } = require('electron');

// Only the packaged startup document receives these display-only stages.
let startupStage = 'starting';
let startupTipsReady = false;
let startupTipTimer = null;
let startupTipIndex = 0;
let startupMotionQuery = null;
let startupFailure = null;
let startupSlow = false;
// English is the built-in fallback (the public default language). The main
// process supplies the learner's language before the first paint and again
// whenever the page reloads.
let startupCopy = {
  tips: ["Start from one document and connect reading, questions and understanding.", "Every practice is kept, so next time you continue where you left off.", "Model and API settings can be changed inside the app at any time."],
  starting: "Preparing your learning services…",
  opening: "Services are ready. Opening your learning space…",
  "error-services": "The learning services did not finish starting.",
  "error-page": "The services are running, but the learning page did not open.",
  "error-cleanup": "The previous start is still being cleaned up.",
  noteStarting: "DeepSteam opens automatically when everything is ready. Your workspaces, courses and records are kept.",
  noteFailed: "Your learning records and model settings are kept. You can try again or open the startup logs.",
  slow: "This start is taking longer than usual. The first start after installing or updating can take a few minutes.",
  phaseStarting: "Preparing",
  phaseOpening: "Almost there",
  phaseFailed: "Needs a retry",
  ready: "Ready",
  copy: "Copy details",
  copied: "Copied",
  copyFailed: "Could not copy. Use \"Open startup logs\" instead.",
  logsFailed: "Could not open the log folder. Reopen the app and try again.",
  details: {"engine": ["Restoring chats and records", "Checking knowledge bases", "Loading model and tool settings"], "harness": ["Loading workspaces and tools", "Checking folder access"], "classroom": ["Preparing classroom scenes"], "renderer": ["Preparing PDF, slides and formulas"], "interface": ["Starting the interface"], "portal": ["Connecting the services"]},
};
const startupServiceNames = Object.freeze(['engine', 'harness', 'classroom', 'renderer', 'interface', 'portal']);
function isStartupDocument() {
  return window.location.protocol === 'file:' && document.documentElement.dataset.deepsteamStartup === 'true';
}
function cleanText(value, limit = 600) {
  return typeof value === 'string' ? value.slice(0, limit) : null;
}
function applyStartupCopy() {
  if (!isStartupDocument()) return;
  for (const element of document.querySelectorAll?.('[data-i18n]') || []) {
    const value = cleanText(startupCopy[element.dataset.i18n], 300);
    if (value) element.textContent = value;
  }
  for (const element of document.querySelectorAll?.('[data-i18n-aria]') || []) {
    const value = cleanText(startupCopy[element.dataset.i18nAria], 300);
    if (value) element.setAttribute('aria-label', value);
  }
  const tip = document.getElementById('startup-tip');
  if (tip && startupCopy.tips[startupTipIndex]) tip.textContent = startupCopy.tips[startupTipIndex];
}
function stopStartupTips() {
  if (startupTipTimer !== null) window.clearInterval(startupTipTimer);
  startupTipTimer = null;
}
function updateStartupTips() {
  if (!startupTipsReady || !isStartupDocument()) return;
  const paused = document.hidden || startupStage.startsWith('error-');
  document.documentElement.dataset.startupPaused = String(paused);
  // Tips describe existing capabilities, never invented startup operations. They
  // rotate independently of service readiness and cannot delay navigation.
  if (paused || startupMotionQuery?.matches) { stopStartupTips(); return; }
  if (startupTipTimer !== null) return;
  startupTipTimer = window.setInterval(() => {
    const tip = document.getElementById('startup-tip');
    if (!tip) { stopStartupTips(); return; }
    startupTipIndex = (startupTipIndex + 1) % startupCopy.tips.length;
    tip.textContent = startupCopy.tips[startupTipIndex];
    tip.dataset.tipVariant = tip.dataset.tipVariant === '0' ? '1' : '0';
  }, 4200);
}
function renderStartupStage() {
  if (!isStartupDocument()) return;
  const content = document.getElementById('startup-content');
  const status = document.getElementById('startup-status');
  const progress = document.getElementById('startup-progress');
  const note = document.getElementById('startup-note');
  const fix = document.getElementById('startup-fix');
  const actions = document.getElementById('startup-actions');
  const retry = document.getElementById('startup-retry');
  const copyButton = document.getElementById('startup-copy');
  if (!content || !status || !progress || !note) return;
  const failed = startupStage.startsWith('error-');
  // A specific explanation (what failed, why, one fix) replaces the generic line.
  const detail = failed ? startupFailure : null;
  const message = detail?.title || startupCopy[startupStage];
  document.documentElement.dataset.startupStage = startupStage;
  status.textContent = message;
  progress.hidden = failed;
  progress.setAttribute('aria-valuetext', message);
  content.setAttribute('aria-busy', String(!failed));
  note.textContent = detail ? [detail.cause, detail.kept].filter(Boolean).join(' ')
    : failed ? startupCopy.noteFailed : startupSlow && startupStage === 'starting' ? startupCopy.slow : startupCopy.noteStarting;
  if (fix) { fix.textContent = detail?.fix || ''; fix.hidden = !detail?.fix; }
  const phase = document.getElementById('startup-phase-label');
  if (phase) phase.textContent = failed ? startupCopy.phaseFailed : startupStage === 'opening' ? startupCopy.phaseOpening : startupCopy.phaseStarting;
  const servicesReady = startupStage === 'opening' || startupStage === 'error-page';
  const serviceStep = document.getElementById('startup-step-services');
  const pageStep = document.getElementById('startup-step-page');
  if (serviceStep) {
    serviceStep.dataset.state = servicesReady ? 'complete' : 'active';
    if (servicesReady) serviceStep.removeAttribute('aria-current');
    else serviceStep.setAttribute('aria-current', 'step');
  }
  if (pageStep) {
    pageStep.dataset.state = servicesReady ? 'active' : 'pending';
    if (servicesReady) pageStep.setAttribute('aria-current', 'step');
    else pageStep.removeAttribute('aria-current');
  }
  if (actions) actions.hidden = !failed;
  if (retry) retry.disabled = !failed;
  if (copyButton) copyButton.hidden = !detail;
  updateStartupTips();
  renderStartupServices();
}
// deepsteam:startup-services: tick each part as its local service answers.
let startupServices = {};
let startupDetailTick = 0;
let startupDetailTimer = null;
function renderStartupServices() {
  if (!isStartupDocument()) return;
  const servicesDone = startupStage === 'opening' || startupStage === 'error-page';
  const failed = startupStage.startsWith('error-');
  let ready = 0;
  for (const name of startupServiceNames) {
    const row = document.getElementById(`startup-svc-${name}`);
    if (!row) continue;
    const up = servicesDone || startupServices[name] === true;
    if (up) ready += 1;
    row.dataset.state = up ? 'complete' : failed ? 'pending' : 'active';
    const detail = row.querySelector('.svc-detail');
    const lines = startupCopy.details[name];
    if (detail) detail.textContent = up ? startupCopy.ready : lines[startupDetailTick % lines.length];
  }
  const phase = document.getElementById('startup-phase-label');
  if (phase && startupStage === 'starting') phase.textContent = `${startupCopy.phaseStarting} · ${ready}/${startupServiceNames.length}`;
  const rotate = startupTipsReady && !document.hidden && !failed && !servicesDone && !startupMotionQuery?.matches;
  if (startupDetailTimer === null && rotate) {
    startupDetailTimer = window.setInterval(() => { startupDetailTick += 1; renderStartupServices(); }, 2600);
  }
  if (startupDetailTimer !== null && !rotate) { window.clearInterval(startupDetailTimer); startupDetailTimer = null; }
}
ipcRenderer.on('deepsteam:startup-services', (_event, states) => {
  if (!states || typeof states !== 'object') return;
  startupServices = Object.fromEntries(startupServiceNames.map(name => [name, states[name] === true]));
  renderStartupServices();
});
// Wording only: strings and string lists are accepted, nothing executable.
function acceptStartupCopy(value) {
  if (!value || typeof value !== 'object' || !isStartupDocument()) return false;
  const next = { ...startupCopy };
  for (const [key, item] of Object.entries(value)) {
    if (key === 'tips' && Array.isArray(item) && item.length && item.every(tip => typeof tip === 'string')) next.tips = item.slice(0, 6).map(tip => tip.slice(0, 300));
    else if (key === 'details' && item && typeof item === 'object') {
      next.details = { ...startupCopy.details };
      for (const name of startupServiceNames) if (Array.isArray(item[name]) && item[name].length && item[name].every(line => typeof line === 'string')) next.details[name] = item[name].slice(0, 4);
    } else if (typeof item === 'string' && key !== 'details' && key !== 'tips') next[key] = item.slice(0, 600);
  }
  startupCopy = next;
  if (typeof value.language === 'string' && /^[a-z]{2}(-[A-Z]{2})?$/.test(value.language)) document.documentElement.lang = value.language;
  if (value.dir === 'rtl' || value.dir === 'ltr') document.documentElement.dir = value.dir;
  return true;
}
ipcRenderer.on('deepsteam:startup-copy', (_event, value) => {
  if (!acceptStartupCopy(value)) return;
  applyStartupCopy();
  renderStartupStage();
});
ipcRenderer.on('deepsteam:startup-failure', (_event, value) => {
  if (!value || typeof value !== 'object') return;
  const title = cleanText(value.title);
  if (!title) return;
  startupFailure = { title, cause: cleanText(value.cause), fix: cleanText(value.fix), kept: cleanText(value.kept) };
  renderStartupStage();
});
ipcRenderer.on('deepsteam:startup-slow', () => {
  startupSlow = true;
  renderStartupStage();
});
// DeepSteam 2026-10-16 transition
ipcRenderer.on('deepsteam:startup-exit', () => {
  if (isStartupDocument()) document.documentElement.classList.add('ds-exit');
});
ipcRenderer.on('deepsteam:startup-status', (_event, stage) => {
  if (!['starting', 'opening', 'error-services', 'error-page', 'error-cleanup'].includes(stage)) return;
  // A new attempt starts clean: the earlier explanation and slow note go.
  if (!stage.startsWith('error-')) { startupFailure = null; if (stage !== startupStage) startupSlow = false; }
  startupStage = stage;
  renderStartupStage();
});
// Ask for the learner's wording synchronously while the page is still loading,
// so it never paints in the fallback language first. The main process answers
// only the startup page; anything else, or no answer, keeps the fallback.
let earlyStartupCopy = null;
if (window.location?.protocol === 'file:' && typeof ipcRenderer.sendSync === 'function') {
  try { earlyStartupCopy = ipcRenderer.sendSync('deepsteam:startup-copy-now'); } catch {}
}
window.addEventListener('DOMContentLoaded', () => {
  if (earlyStartupCopy) { acceptStartupCopy(earlyStartupCopy); earlyStartupCopy = null; }
  applyStartupCopy();
  renderStartupStage();
  if (!isStartupDocument()) return;
  startupTipsReady = true;
  startupMotionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)') || null;
  const updateTimers = () => { updateStartupTips(); renderStartupServices(); };
  startupMotionQuery?.addEventListener('change', updateTimers);
  document.addEventListener('visibilitychange', updateTimers);
  window.addEventListener('pagehide', () => {
    startupTipsReady = false;
    stopStartupTips();
    renderStartupServices();
  }, { once: true });
  updateTimers();
  const retry = document.getElementById('startup-retry');
  const logs = document.getElementById('startup-logs');
  const copyButton = document.getElementById('startup-copy');
  retry?.addEventListener('click', async () => {
    retry.disabled = true;
    try { if (!(await ipcRenderer.invoke('deepsteam:retry-startup'))) renderStartupStage(); }
    catch { renderStartupStage(); }
  });
  copyButton?.addEventListener('click', async () => {
    copyButton.disabled = true;
    let copied = false;
    try { copied = await ipcRenderer.invoke('deepsteam:copy-startup-details') === true; } catch {}
    copyButton.textContent = copied ? startupCopy.copied : startupCopy.copy;
    if (!copied) document.getElementById('startup-note').textContent = startupCopy.copyFailed;
    window.setTimeout(() => { copyButton.textContent = startupCopy.copy; copyButton.disabled = false; }, 1800);
  });
  logs?.addEventListener('click', async () => {
    logs.disabled = true;
    try {
      if (!(await ipcRenderer.invoke('deepsteam:open-startup-logs'))) document.getElementById('startup-note').textContent = startupCopy.logsFailed;
    } catch { document.getElementById('startup-note').textContent = startupCopy.logsFailed; }
    finally { logs.disabled = false; }
  });
}, { once: true });
contextBridge.exposeInMainWorld('deepsteamDesktop', Object.freeze({
  domesticVideo: (options) => ipcRenderer.invoke('deepsteam:domestic-video', options),
  bilibiliPlayback: (options) => ipcRenderer.invoke('deepsteam:bilibili-playback', options),
  bilibiliSessionStatus: () => ipcRenderer.invoke('deepsteam:bilibili-status'),
  onBilibiliSessionChanged: (callback) => {
    if (typeof callback !== 'function') return () => {};
    const listener = () => callback();
    ipcRenderer.on('deepsteam:bilibili-session-changed', listener);
    return () => ipcRenderer.removeListener('deepsteam:bilibili-session-changed', listener);
  },
  openBilibiliLogin: () => ipcRenderer.invoke('deepsteam:bilibili-login'),
  signOutBilibili: () => ipcRenderer.invoke('deepsteam:bilibili-signout'),
  importBilibiliSubtitles: (options) => ipcRenderer.invoke('deepsteam:bilibili-subtitles', options),
  openOfficial: (url) => ipcRenderer.invoke('deepsteam:open-official', String(url)),
  pickWorkspaceDirectory: () => ipcRenderer.invoke('deepsteam:pick-workspace-directory'),
  openWorkspaceDirectory: (directory) => ipcRenderer.invoke('deepsteam:open-workspace-directory', String(directory)),
  openRegisteredWorkspaceDirectory: (workspaceId) => ipcRenderer.invoke('deepsteam:open-registered-workspace-directory', String(workspaceId)),
  // No renderer-supplied flags: native confirmation owns all uninstall choices.
  openUninstaller: () => ipcRenderer.invoke('deepsteam:open-uninstaller'),
  // Shown only while the learner is not looking at DeepSteam; main decides.
  learnerNotice: (message) => ipcRenderer.invoke('deepsteam:learner-notice', { title: String(message?.title ?? ''), text: String(message?.text ?? '') }),
  // Internal transport capability only. Callers must never present this URL as
  // user configuration or navigation; authority is checked again by main.
  webSocketUrl: (requestPath) => typeof requestPath === 'string' ? ipcRenderer.sendSync('deepsteam:websocket-url', requestPath) : null,
  version: '1.1.0',
}));
