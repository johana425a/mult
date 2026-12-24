'use strict';

const { app, BrowserWindow, WebContentsView, dialog, ipcMain, shell, protocol, session, net, Tray, Menu, nativeImage, clipboard, screen } = require('electron');
const { Buffer } = require('node:buffer');
const { spawn, spawnSync } = require('node:child_process');
const tcp = require('node:net');
const fs = require('node:fs');
const os = require('node:os');
const { createHash, randomBytes } = require('node:crypto');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { isLocalPage, canonicalLocalPage, isOfficialLink, isExternalPage } = require('./policy.cjs');
const { createFileWindows, sizeOnScreen } = require('./file-window.cjs');
const { attachEditMenu } = require('./edit-menu.cjs');
const { SCHEME, PRIVILEGES, SERVICES, applicationOrigin, forwardRequest, socketUrl, websocketHeaders, sessionFetcher, verifyRetainedCookies, allowApplicationRequest, applicationHeaders, loopbackFetch } = require('./transport.cjs');
const { MIGRATION_PATH, MIGRATION_HTML, migrateOwnedOriginStorage } = require('./storage-migration.cjs');
const { createBilibiliBridge } = require('./bilibili.cjs');
const { createEmbeddedMediaBridge } = require('./embedded-media.cjs');
const { createUiToken, publishUiToken } = require('./ui-token.cjs');
const startupCopy = require('./startup-copy.cjs');
const { readReport, supportText } = require('./startup-report.cjs');
const { createServiceWatch, probe: probeService } = require('./service-watch.cjs');
const { createPreferences, modelUsable, chooseStartRoute, safeRoute, sameDay } = require('./desktop-preferences.cjs');
const previousInstall = require('./previous-install.cjs');
const { createLearnerNotice } = require('./learner-notice.cjs');

protocol.registerSchemesAsPrivileged([{ scheme: SCHEME, privileges: PRIVILEGES }]);

// Nothing before the first window may throw: a raw Electron error box is the
// worst first impression. Problems found here are shown on the calm startup
// screen instead, with a retry (a relaunch) and copyable details.
let bootProblem = null;
function resolveRoot() {
  const requested = process.argv.find((item) => item.startsWith('--install-root='));
  const candidates = [requested && requested.slice('--install-root='.length), path.resolve(__dirname, '..'), path.resolve(__dirname, '..', '..', '..', '..')];
  return candidates.find((candidate) => { try { return candidate && fs.existsSync(path.join(candidate, 'scripts', 'desktop_runtime.py')); } catch { return false; } });
}
const root = resolveRoot() || null;
if (!root) bootProblem = { reason: 'boot_install', services: [] };
const startInBackground = process.argv.includes('--background');
const pythonCandidates = root ? [path.join(root, 'runtime', 'python', 'python.exe'), path.join(root, 'runtime', 'portal-venv', 'Scripts', 'python.exe')] : [];
const python = pythonCandidates.find((candidate) => { try { return fs.existsSync(candidate); } catch { return false; } });
if (root && !python) bootProblem = { reason: 'missing_runtime', file: 'runtime/python/python.exe', services: [] };
// This product owns its Electron session, never another browser profile.
let stateRoot = root;
if (root) {
  try { stateRoot = JSON.parse(fs.readFileSync(path.join(root, 'deepsteam-storage.json'), 'utf8').replace(/^\uFEFF/, '')).state_root || root; } catch {}
  try {
    for (const directory of [path.join(stateRoot, 'runtime', 'desktop-profile'), path.join(stateRoot, 'cache', 'desktop-session'), path.join(stateRoot, 'cache', 'desktop-browser'), path.join(stateRoot, 'cache', 'desktop-temp'), path.join(stateRoot, 'cache', 'desktop-crash'), path.join(stateRoot, 'logs', 'desktop')]) fs.mkdirSync(directory, { recursive: true });
    app.setPath('userData', path.join(stateRoot, 'runtime', 'desktop-profile'));
    app.setPath('sessionData', path.join(stateRoot, 'cache', 'desktop-session'));
    app.setPath('temp', path.join(stateRoot, 'cache', 'desktop-temp'));
    app.setPath('crashDumps', path.join(stateRoot, 'cache', 'desktop-crash'));
    app.setAppLogsPath(path.join(stateRoot, 'logs', 'desktop'));
    process.env.TEMP = path.join(stateRoot, 'cache', 'desktop-temp');
    process.env.TMP = process.env.TEMP;
    app.commandLine.appendSwitch('disk-cache-dir', path.join(stateRoot, 'cache', 'desktop-browser'));
  } catch {
    // A missing data drive or a read-only folder: explain it, never crash.
    bootProblem = bootProblem || { reason: 'boot_storage', services: [] };
  }
}
// First launch beside an older installation: its window profile (classroom
// records kept in the browser storage, preferences) can only be copied before
// Chromium opens this profile. The rest is copied before the services start.
const previousInstallRelaunched = process.argv.includes(previousInstall.RELAUNCH_FLAG);
if (root && python && !bootProblem) previousInstall.runProfilePhase({ fs, path, spawnSync, python, root, stateRoot });
const preferences = createPreferences({ fs, folder: stateRoot ? path.join(stateRoot, 'runtime', 'desktop-profile') : path.join(os.tmpdir(), 'deepsteam-unavailable') });
let language = 'en';

let window = null;
let closing = false;
let explicitQuit = false;
let tray = null;
let stopped = false;
let lifecycle = null;
let startupStage = 'starting';
let startupAttempt = null;
let servicesStarted = false;
let claimNeedsCleanup = false;
let cancelPageLoad = null;
let workspaceDirectoryDialogPending = false;
let workspaceDirectoryWindowClosing = false;
let uninstallWindowProcess = null;
let applicationStorageReady = false;
let storageMigrationAbort = null;
const migrationContents = new Set();
const workspaceDirectoryGrants = new Map();
const claim = `${process.pid}-${Date.now()}`;
const startupFile = path.join(__dirname, 'starting.html');
const startupURL = pathToFileURL(startupFile).href;
const projectLogs = stateRoot ? path.join(stateRoot, 'logs') : null;
function recordCaptionEvent(event, details = {}) {
  // Fixed diagnostic labels only; never log credentials, URLs or caption text.
  const entry = { at: new Date().toISOString(), event, ...details };
  try { fs.appendFileSync(path.join(projectLogs, 'desktop', 'bilibili-events.jsonl'), JSON.stringify(entry) + '\n', 'utf8'); } catch {}
}

// A window close hides the UI; only an explicit quit stops owned services.
function showMainWindow() {
  if (!window || window.isDestroyed()) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

// Settings refuses to be left while it holds changes nobody saved. Electron
// asks nobody about that: it cancels the close without a word, and a quit had
// by then already hidden the window and stopped the services. What stayed was
// a hidden process that also kept DeepSteam from ever opening again.
const UNLOAD_QUESTION = "(() => { const event = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(event); return event.defaultPrevented; })()";
function unsavedDialog() {
  const words = currentWords();
  return { type: 'question', title: words.unsavedTitle, message: words.unsavedMessage, detail: words.unsavedDetail,
    buttons: [words.unsavedLeave, words.unsavedStay], defaultId: 1, cancelId: 1, noLink: true };
}
async function pageAgreesToQuit() {
  const owner = window;
  const asked = owner.webContents.executeJavaScript(UNLOAD_QUESTION).then(Boolean, () => false);
  // A page that hangs must not be able to keep the program open.
  const objects = await Promise.race([asked, new Promise(resolve => setTimeout(() => resolve(false), 1500))]);
  if (!objects || closing || owner !== window || owner.isDestroyed()) return true;
  showMainWindow();
  return (await dialog.showMessageBox(owner, unsavedDialog())).response === 0;
}

let quitQuestionOpen = false;
function requestQuit({ ask = true } = {}) {
  const quit = () => { explicitQuit = true; app.quit(); };
  if (!ask || closing || !window || window.isDestroyed() || !isLocalPage(window.webContents.getURL())
    || typeof window.webContents.executeJavaScript !== 'function') return quit();
  if (quitQuestionOpen) return;
  quitQuestionOpen = true;
  void pageAgreesToQuit().catch(() => true).then((leave) => { quitQuestionOpen = false; if (leave) quit(); });
}

function quitTargetsThisInstall(args) {
  const requested = args.find(item => item.startsWith('--install-root='));
  return args.includes('--quit') && Boolean(requested) &&
    path.resolve(requested.slice('--install-root='.length)).toLowerCase() === path.resolve(root).toLowerCase();
}

function createTray() {
  // Electron supplies these APIs; the guard also permits headless startup tests.
  if (!Tray || !Menu || !nativeImage) return;
  const size = 32;
  const pixels = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const rounded = x >= 5 && x < 27 || y >= 5 && y < 27 ||
      (x - (x < 16 ? 5 : 26)) ** 2 + (y - (y < 16 ? 5 : 26)) ** 2 <= 25;
    if (!rounded) continue;
    const book = y >= 18 && y <= 25 && x >= 7 && x <= 24 && x !== 15 && x !== 16;
    const steam = y >= 7 && y <= 14 && [10, 16, 22].some(cx => x === cx + (y % 4 < 2 ? 0 : 1));
    const color = book || steam ? [244, 240, 232, 255] : [211, 116, 75, 255];
    for (let c = 0; c < 4; c++) pixels[(y * size + x) * 4 + c] = color[c];
  }
  // DeepSteam 2026-10-15: brand icon file; the drawn bitmap stays as a fallback.
  const fileIcon = nativeImage.createFromPath(path.join(__dirname, 'tray.png'));
  tray = new Tray(fileIcon.isEmpty() ? nativeImage.createFromBitmap(pixels, { width: size, height: size }) : fileIcon);
  tray.on('double-click', showMainWindow);
  tray.on('click', showMainWindow);
  tray.on('balloon-click', showMainWindow);
  refreshTrayMenu();
}

// The tray menu also changes what closing the window does (see the close
// prompt in makeWindow); the same choice is stored for the next launch.
function refreshTrayMenu() {
  if (!tray || !Menu) return;
  const words = startupCopy.shellCopy(language);
  try {
    tray.setToolTip(words.trayTooltip);
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: words.trayOpen, click: showMainWindow },
      { label: words.trayKeep, type: 'checkbox', checked: preferences.read().close_action === 'tray',
        click: (item) => { preferences.write({ close_action: item?.checked ? 'tray' : 'quit' }); refreshTrayMenu(); } },
      { type: 'separator' },
      { label: words.trayQuit, click: () => requestQuit() },
    ]));
  } catch {}
}

function failureCode(error) {
  if (Number.isInteger(error?.errno)) return `NET_${error.errno}`;
  return /^[A-Z][A-Z0-9_-]{0,47}$/.test(error?.code || '') ? error.code : 'UNKNOWN';
}

function recordStartupFailure(phase, error, port = null) {
  // Never persist stderr, arbitrary error messages, URLs, or stack traces.
  if (!['service_start', 'page_open', 'owned_cleanup', 'asset_cache', 'video_observer', 'ui_token', 'boot', 'main_process'].includes(phase)) return;
  const entry = { timestamp: new Date().toISOString(), phase, port: port === 3792 ? port : null, code: failureCode(error) };
  try { fs.appendFileSync(path.join(projectLogs, 'desktop', 'startup-events.jsonl'), `${JSON.stringify(entry)}\n`, 'utf8'); } catch {}
}

function recordStartupProgress(phase) {
  if (!['service_starting', 'services_ready', 'page_opening', 'page_loaded'].includes(phase)) return;
  const entry = { timestamp: new Date().toISOString(), phase, port: phase.startsWith('page_') ? 3792 : null, code: 'OK' };
  if (phase === 'page_loaded') entry.transport = isFrontendPage(window?.webContents.getURL()) ? 'desktop-scheme' : 'invalid';
  try { fs.appendFileSync(path.join(projectLogs, 'desktop', 'startup-events.jsonl'), `${JSON.stringify(entry)}\n`, 'utf8'); } catch {}
}

function recordServiceEvent(event, services, error = null) {
  // Fixed event names and service names only, like the two records above.
  const entry = { timestamp: new Date().toISOString(), phase: event, port: null, services, code: error ? failureCode(error) : 'OK' };
  try { fs.appendFileSync(path.join(projectLogs, 'desktop', 'startup-events.jsonl'), `${JSON.stringify(entry)}\n`, 'utf8'); } catch {}
}

function updateStartupStage(stage) {
  if (!['starting', 'opening', 'error-services', 'error-page', 'error-cleanup'].includes(stage)) return;
  startupStage = stage;
  if (window && !window.isDestroyed() && window.webContents.getURL() === startupURL) window.webContents.send('deepsteam:startup-status', stage);
}

// deepsteam:startup-services: which local services already accept connections.
// A row on the startup screen is ticked only when its port really answers.
const STARTUP_SERVICE_PORTS = Object.freeze({ engine: 8011, harness: 3796, classroom: 3793, renderer: 3794, interface: 3792, portal: 3791 });
let startupServiceTimer = null;
let startupServiceStates = {};
function probeStartupPort(port) {
  return new Promise((resolve) => {
    const socket = tcp.connect({ host: '127.0.0.1', port });
    const done = (ok) => { socket.destroy(); resolve(ok); };
    socket.setTimeout(400);
    socket.once('connect', () => done(true));
    socket.once('error', () => done(false));
    socket.once('timeout', () => done(false));
  });
}
function sendStartupServices() {
  if (window && !window.isDestroyed() && window.webContents.getURL() === startupURL) window.webContents.send('deepsteam:startup-services', startupServiceStates);
}
function watchStartupServices() {
  if (startupServiceTimer !== null) return;
  const tick = async () => {
    const entries = await Promise.all(Object.entries(STARTUP_SERVICE_PORTS).map(async ([name, port]) => [name, await probeStartupPort(port)]));
    if (startupServiceTimer === null) return;
    startupServiceStates = Object.fromEntries(entries);
    sendStartupServices();
  };
  startupServiceTimer = setInterval(() => { void tick(); }, 500);
  void tick();
}
function stopStartupServices(allReady) {
  if (startupServiceTimer !== null) clearInterval(startupServiceTimer);
  startupServiceTimer = null;
  if (allReady) { startupServiceStates = Object.fromEntries(Object.keys(STARTUP_SERVICE_PORTS).map(name => [name, true])); sendStartupServices(); }
}

// The local patcher can change compiled assets without changing their URLs.
// Read the shipped static files asynchronously in bounded batches on cold launch.
async function frontendCacheVersion() {
  const manifestPath = path.join(root, 'runtime', 'native-frontend.json');
  if (!fs.existsSync(manifestPath)) return 'desktop-wheel-v3';
  const manifest = JSON.parse(await fs.promises.readFile(manifestPath, 'utf8'));
  const base = path.resolve(root, 'runtime', 'native-frontends');
  const build = path.resolve(root, manifest.root);
  const relative = path.relative(base, build);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('Invalid frontend root');
  // Builds from scripts/deeptutor_frontend_build.py use the second name.
  const folder = ['.next-contest', '.next-contest-native'].map(name => path.join(build, name, 'static'))
    .find(candidate => fs.existsSync(candidate));
  if (!folder) throw new Error('Missing frontend static files');
  const files = [];
  async function collect(directory) {
    for (const entry of await fs.promises.readdir(directory, { withFileTypes: true })) {
      const file = path.join(directory, entry.name);
      if (entry.isDirectory()) await collect(file);
      else if (entry.isFile() && /\.(?:js|css)$/i.test(entry.name)) files.push(file);
    }
  }
  await collect(folder);
  if (!files.length) throw new Error('Missing frontend static files');
  const hash = createHash('sha256').update(relative);
  files.sort();
  for (let start = 0; start < files.length; start += 16) {
    const batch = files.slice(start, start + 16);
    const bytes = await Promise.all(batch.map(file => fs.promises.readFile(file)));
    for (let i = 0; i < batch.length; i++) {
      hash.update(JSON.stringify([path.relative(folder, batch[i]), bytes[i].length])).update(bytes[i]);
    }
  }
  return 'desktop-static-v3-' + hash.digest('hex');
}

// Each service start gets a fresh attempt id; desktop_runtime.py writes the
// structured result (codes, services, ports; never log text or secrets) to
// logs/desktop/startup-report.json and the window reads back only its own.
function readStartupReport(attempt) {
  if (!projectLogs || !attempt) return null;
  try { return readReport(JSON.parse(fs.readFileSync(path.join(projectLogs, 'desktop', 'startup-report.json'), 'utf8')), { claim, attempt }); }
  catch { return null; }
}

function runLifecycle(action) {
  return new Promise((resolve, reject) => {
    const env = { ...process.env };
    for (const key of Object.keys(env)) if (key.endsWith('_API_KEY') || ['ANTHROPIC_AUTH_TOKEN', 'OPENAI_BASE_URL'].includes(key)) delete env[key];
    const attempt = action === 'stop-owned' ? null : randomBytes(8).toString('hex');
    const args = ['-I', '-B', path.join(root, 'scripts', 'desktop_runtime.py'), action, '--claim', claim];
    if (attempt) args.push('--attempt', attempt);
    const child = spawn(python, args, { cwd: root, env, windowsHide: true, stdio: 'ignore' });
    lifecycle = child;
    child.once('error', (error) => { if (lifecycle === child) lifecycle = null; reject(error); });
    child.once('exit', (code) => {
      if (lifecycle === child) lifecycle = null;
      if (code === 0) { resolve(); return; }
      reject(Object.assign(new Error('Local service lifecycle failed.'), { code: Number.isInteger(code) ? `EXIT_${code}` : 'PROCESS_INTERRUPTED', report: readStartupReport(attempt) }));
    });
  });
}

// Only runs while an application page is open. The startup screen has its own
// retry, so two lifecycle actions never run beside each other.
const serviceWatch = createServiceWatch({
  ports: STARTUP_SERVICE_PORTS,
  check: (port) => probeService(tcp, port),
  restart: () => runLifecycle('ensure-owned'),
  report: recordServiceEvent,
});

function isFrontendPage(value) {
  return applicationOrigin(value) === 'deepsteam://app';
}

async function migrateApplicationStorage() {
  if (applicationStorageReady) return;
  const origins = Object.entries(SERVICES).filter(([name]) => name !== 'gateway').map(([name, port]) => ({ from: `http://127.0.0.1:${port}`, to: `deepsteam://${name}` }));
  const legacy = new Set(origins.map(item => `${item.from}${MIGRATION_PATH}`));
  // The old-origin migration document is inert and belongs only to this
  // product's existing Electron session. Original browser stores are retained.
  await session.defaultSession.protocol.handle('http', request => {
    if (legacy.has(request.url) && request.method === 'GET') return new Response(MIGRATION_HTML, { headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' } });
    return net.fetch(request, { bypassCustomProtocolHandlers: true });
  });
  try {
    storageMigrationAbort = new AbortController();
    await migrateOwnedOriginStorage({ BrowserWindow, session: session.defaultSession, origins,
      loadMigrationDocument: (migrationWindow, origin) => {
        const id = migrationWindow.webContents.id;
        migrationContents.add(id);
        migrationWindow.once('closed', () => migrationContents.delete(id));
        return migrationWindow.loadURL(`${origin}${MIGRATION_PATH}`);
      },
      // HTTP and WebSocket transport deliberately reuse this product's
      // original cookie jar. No authentication token enters renderer storage.
      migrateCookies: verifyRetainedCookies, signal: storageMigrationAbort.signal });
    applicationStorageReady = true;
  } finally { storageMigrationAbort = null; session.defaultSession.protocol.unhandle('http'); }
}

// One value per launch (ADR-0017). It is written to the protected state
// folder before the first portal request leaves this process, and the portal
// compares each request with that file. It never reaches the renderer.
const desktopUiToken = createUiToken();
let uiTokenPublished = false;
let uiTokenFailureRecorded = false;
function currentUiToken() {
  if (!uiTokenPublished) {
    try { publishUiToken(stateRoot, desktopUiToken); uiTokenPublished = true; }
    catch (error) {
      if (!uiTokenFailureRecorded) recordStartupFailure('ui_token', error);
      uiTokenFailureRecorded = true;
    }
  }
  return desktopUiToken;
}

const addEditMenu = (owner) => attachEditMenu(owner, { Menu, clipboard, isExternalPage, words: currentWords });
const fileWindows = createFileWindows({ BrowserWindow, screen, applicationOrigin, isExternalPage, openExternalPage, icon: path.join(__dirname, 'icon.png'), onOpen: addEditMenu });

function installApplicationTransport() {
  const fetchOwnedService = sessionFetcher(session.defaultSession);
  session.defaultSession.webRequest.onBeforeRequest({ urls: ['deepsteam://*/*'] }, (details, callback) => {
    callback({ cancel: !fileWindows.allows(details) && !allowApplicationRequest(details, window?.webContents, migrationContents, MIGRATION_PATH) });
  });
  session.defaultSession.on('will-download', (_event, item, contents) => fileWindows.downloading(contents, item));
  protocol.handle(SCHEME, async request => {
    const origin = applicationOrigin(request.url);
    if (origin && new URL(request.url).pathname === MIGRATION_PATH && request.method === 'GET') return new Response(MIGRATION_HTML, { headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' } });
    const response=await forwardRequest(request, fetchOwnedService, { uiToken: currentUiToken, language: () => language });
    if(request.url==='deepsteam://app/connect')recordCaptionEvent('app_document_response',{status:response.status});
    return fileWindows.present(request, response);
  });
  session.defaultSession.webRequest.onBeforeSendHeaders({ urls: ['deepsteam://*/*', 'ws://127.0.0.1/*', 'wss://127.0.0.1/*'] }, async (details, callback) => {
    if (fileWindows.allows(details)) { callback({ requestHeaders: fileWindows.requestHeaders(details) }); return; }
    if (applicationOrigin(details.url)) { callback(applicationHeaders(details, window?.webContents, migrationContents, MIGRATION_PATH)); return; }
    const result = websocketHeaders(details, window?.webContents);
    if (result.cancel) { callback(result); return; }
    try {
      const cookies = await session.defaultSession.cookies.get({ url: details.url.replace(/^ws:/, 'http:') });
      // A pending cookie lookup cannot authorize a replaced/navigated frame.
      if (websocketHeaders(details, window?.webContents).cancel) { callback({ cancel: true }); return; }
      result.requestHeaders.cookie = cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ');
      callback(result);
    } catch { callback({ cancel: true }); }
  });
}

// DeepSteam 2026-10-16 transition: the startup art spirals into its center point, then the app fades in.
const APP_FADE_CSS = '@keyframes dsAppIn{from{opacity:0}to{opacity:1}}body{animation:dsAppIn .55s cubic-bezier(.16,1,.3,1) both}';
function playStartupExit() {
  if (closing || !window || window.isDestroyed() || window.webContents.getURL() !== startupURL) return Promise.resolve();
  try { window.webContents.send('deepsteam:startup-exit'); } catch { return Promise.resolve(); }
  return new Promise((resolve) => setTimeout(resolve, 900));
}
function fadeInFrontend(contents) {
  const onReady = () => { if (isFrontendPage(contents.getURL())) contents.insertCSS(APP_FADE_CSS).catch(() => {}); };
  contents.on('dom-ready', onReady);
  setTimeout(() => contents.removeListener('dom-ready', onReady), 15000);
}

function loadHomepage(target = 'deepsteam://app/connect') {
  const activeWindow = window;
  const contents = activeWindow.webContents;
  return new Promise((resolve, reject) => {
    let settled = false;
    let aborted = false;
    let redirectObserved = false;
    let loadingStopped = false;
    const finish = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(deadline);
      contents.removeListener('did-finish-load', onLoaded);
      contents.removeListener('did-fail-load', onFailed);
      contents.removeListener('did-start-navigation', onNavigation);
      contents.removeListener('did-stop-loading', onStopped);
      if (cancelPageLoad === cancel) cancelPageLoad = null;
      error ? reject(error) : resolve();
    };
    const onLoaded = () => {
      if (isFrontendPage(contents.getURL())) finish();
    };
    const onFailed = (_event, errorCode, _description, _url, isMainFrame) => {
      if (!isMainFrame || errorCode === -3) return;
      finish(Object.assign(new Error('Local page failed to load.'), { errno: errorCode }));
    };
    const onNavigation = (_event, url, _isInPlace, isMainFrame) => {
      if (isMainFrame && isFrontendPage(url)) {
        loadingStopped = false;
        if (url !== target) redirectObserved = true;
      }
    };
    const onStopped = () => {
      loadingStopped = true;
      if (aborted && !contents.isLoadingMainFrame()) finish(Object.assign(new Error('Local navigation was interrupted.'), { code: 'ERR_ABORTED', errno: -3 }));
    };
    const cancel = () => finish(Object.assign(new Error('Desktop closed.'), { code: 'CANCELLED' }));
    // This deadline limits a stuck navigation; it never delays a successful
    // load, and closing the window clears it immediately.
    const deadline = setTimeout(() => finish(Object.assign(new Error('Local page load timed out.'), { code: 'PAGE_LOAD_TIMEOUT' })), 45000);
    cancelPageLoad = cancel;
    contents.on('did-finish-load', onLoaded);
    contents.on('did-fail-load', onFailed);
    contents.on('did-start-navigation', onNavigation);
    contents.on('did-stop-loading', onStopped);
    fadeInFrontend(contents);
    void activeWindow.loadURL(target).then(() => {
      // Electron resolves loadURL only after did-finish-load. Check the actual
      // destination too; a promise result alone cannot bless a remote page.
      if (isFrontendPage(contents.getURL())) finish();
      else finish(Object.assign(new Error('Unexpected page destination.'), { code: 'PAGE_DESTINATION_INVALID' }));
    }).catch((error) => {
      if (settled) return;
      const wasAborted = error?.code === 'ERR_ABORTED' || error?.errno === -3;
      const stillLoading = contents.isLoadingMainFrame();
      if (wasAborted && loadingStopped && !stillLoading) {
        finish(error);
        return;
      }
      if (wasAborted && stillLoading && (redirectObserved || isFrontendPage(contents.getURL()))) {
        // A legal registration/login redirect may cancel the original URL.
        // Its real finish/fail/stop event decides the outcome, without a sleep.
        aborted = true;
        return;
      }
      finish(error);
    });
  });
}

// The learner sees a calm explanation: what failed, the likely cause and one
// concrete fix, in their language. The raw error never leaves this process.
let lastFailure = null;
function failureReport(stage, error) {
  if (error?.report && !error.report.ok) return error.report;
  if (stage === 'error-page') return { reason: 'page', services: [] };
  if (stage === 'error-cleanup') return { reason: 'cleanup', services: [] };
  if (stage === 'error-boot') return bootProblem || { reason: 'boot_install', services: [] };
  return { reason: 'unknown', services: [] };
}
function sendStartupFailure() {
  if (!lastFailure || !window || window.isDestroyed() || window.webContents.getURL() !== startupURL) return;
  try { window.webContents.send('deepsteam:startup-failure', startupCopy.describeFailure(lastFailure.report, language)); } catch {}
}
function sendStartupCopy() {
  if (!window || window.isDestroyed() || window.webContents.getURL() !== startupURL) return;
  try { window.webContents.send('deepsteam:startup-copy', startupWording()); } catch {}
}
function startupWording() {
  const note = previousInstallNote ? { noteStarting: previousInstallNote } : {};
  return { language, dir: startupCopy.direction(language), ...startupCopy.splashCopy(language), ...note };
}

async function showStartupFailure(stage, phase, error, port = null) {
  recordStartupFailure(phase, error, port);
  clearStartupSlowTimer();
  const visibleStage = stage === 'error-boot' ? 'error-services' : stage;
  lastFailure = { stage: visibleStage, report: failureReport(stage, error), code: failureCode(error), at: new Date().toISOString() };
  if (closing || !window || window.isDestroyed()) return false;
  updateStartupStage(visibleStage);
  if (window.webContents.getURL() !== startupURL) {
    try { await window.loadFile(startupFile); }
    catch {
      const words = currentWords();
      dialog.showErrorBox(words.pageErrorTitle, words.pageErrorBody);
      return false;
    }
  }
  updateStartupStage(visibleStage);
  sendStartupFailure();
  return false;
}

// A long first start (after installing or updating) gets a reassuring note
// instead of an unexplained wait; it never changes the real readiness.
let startupSlowTimer = null;
function clearStartupSlowTimer() {
  if (startupSlowTimer !== null) clearTimeout(startupSlowTimer);
  startupSlowTimer = null;
}
function armStartupSlowTimer() {
  clearStartupSlowTimer();
  startupSlowTimer = setTimeout(() => {
    startupSlowTimer = null;
    if (!closing && window && !window.isDestroyed() && window.webContents.getURL() === startupURL && startupStage === 'starting') {
      try { window.webContents.send('deepsteam:startup-slow'); } catch {}
    }
  }, 45000);
}

// Opening page: a configured, usable model goes straight back to the last
// learning page (or the chat home); a first run or a missing model opens the
// connection page. The check is one local read of the portal's connection
// summary, never a model request, and it is bounded so it cannot stall.
async function checkModelUsable() {
  try {
    const response = await loopbackFetch('http://127.0.0.1:3791/api/models/connection', { redirect: 'error', signal: AbortSignal.timeout(2500) });
    if (!response.ok || Number(response.headers.get('content-length') || 0) > 65536) { await response.body?.cancel?.(); return null; }
    const body = await response.text();
    return body.length > 65536 ? null : modelUsable(JSON.parse(body));
  } catch {
    return null; // unknown: the previous launch's knowledge decides
  }
}
async function chooseHomepage() {
  const usable = await checkModelUsable();
  const saved = preferences.read();
  if (usable !== null && usable !== saved.model_ready) preferences.write({ model_ready: usable });
  return `deepsteam://app${chooseStartRoute({ usable, preferences: saved })}`;
}
function rememberRoute(url) {
  const route = isFrontendPage(url) ? safeRoute(url) : null;
  if (!route) return;
  const saved = preferences.read();
  const now = Date.now();
  if (route !== saved.last_route || !sameDay(saved.last_route_at, now)) preferences.write({ last_route: route, last_route_at: now });
}

function startStartup() {
  if (closing || !window || window.isDestroyed()) return Promise.resolve(false);
  if (startupAttempt) return startupAttempt;
  startupAttempt = serviceWatch.stop().then(async () => {
    if (bootProblem) return showStartupFailure('error-boot', 'boot', { code: bootProblem.reason.toUpperCase() });
    if (!servicesStarted || startupStage.startsWith('error-')) {
      const rechecking = servicesStarted;
      updateStartupStage('starting');
      if (!rechecking && claimNeedsCleanup) {
        try { await runLifecycle('stop-owned'); claimNeedsCleanup = false; }
        catch (error) { return showStartupFailure('error-cleanup', 'owned_cleanup', error); }
      }
      if (closing) return false;
      const moved = await carryOverPreviousInstall();
      if (moved !== true) return moved;
      if (closing) return false;
      claimNeedsCleanup = true;
      recordStartupProgress('service_starting');
      watchStartupServices();
      armStartupSlowTimer();
      try { await runLifecycle(rechecking ? 'ensure-owned' : 'start-owned'); servicesStarted = true; clearStartupSlowTimer(); stopStartupServices(true); recordStartupProgress('services_ready'); }
      catch (error) { clearStartupSlowTimer(); stopStartupServices(false); return showStartupFailure('error-services', 'service_start', error); }
    }
    if (closing || !window || window.isDestroyed()) return false;
    lastFailure = null;
    updateStartupStage('opening');
    recordStartupProgress('page_opening');
    try {
      const homepage = chooseHomepage();
      await migrateApplicationStorage(); await playStartupExit(); await loadHomepage(await homepage);
      recordStartupProgress('page_loaded');
      if (!closing) serviceWatch.start();
      return true;
    }
    catch (error) {
      if (closing || error?.code === 'CANCELLED') return false;
      return showStartupFailure('error-page', 'page_open', error, 3792);
    }
  }).finally(() => { startupAttempt = null; });
  return startupAttempt;
}

// Copies the older installation's learner data before any service opens it.
// Returns true to continue starting, or the value startStartup should return.
let previousInstallNote = null;
async function carryOverPreviousInstall() {
  if (!previousInstall.dataPhaseNeeded(previousInstall.journalState({ fs, path, stateRoot }))) return true;
  const sendCopy = (extra) => {
    if (!window || window.isDestroyed() || window.webContents.getURL() !== startupURL) return;
    try { window.webContents.send('deepsteam:startup-copy', { ...startupWording(), ...extra }); } catch {}
  };
  sendCopy(previousInstall.movingCopy(language, null));
  const moveData = () => previousInstall.runDataPhase({ spawn, path, python, root,
    withoutProfile: previousInstallRelaunched,
    onProgress: (progress) => sendCopy(previousInstall.movingCopy(language, progress)) });
  let result = await moveData();
  if (previousInstall.brokeOff(result) && !closing) result = await moveData();
  const step = previousInstall.nextStep(result, { relaunched: previousInstallRelaunched });
  if (step === 'relaunch') {
    // Copy the window profile on a fresh start, before Chromium opens it.
    relaunchAfterStop = true;
    relaunchArguments = [previousInstall.RELAUNCH_FLAG];
    app.quit();
    return false;
  }
  if (step === 'previous_running')
    return showStartupFailure('error-services', 'service_start', { code: 'PREVIOUS_RUNNING',
      report: { ok: false, reason: 'port_in_use', services: [{ service: 'portal', port: 3791, holder_kind: 'deepsteam' }] } });
  if (step === 'file_in_use')
    return showStartupFailure('error-services', 'service_start', { code: 'PREVIOUS_FILE_IN_USE', report: { ok: false, reason: 'file_locked', services: [] } });
  if (step === 'no_space')
    return showStartupFailure('error-services', 'service_start', { code: 'PREVIOUS_NO_SPACE', report: { ok: false, reason: 'disk_full', services: [] } });
  // The interface language came over with the settings.
  if (['done', 'partial'].includes(result?.state)) language = detectStartupLanguage();
  previousInstallNote = previousInstall.resultNote(result, language);
  if (!closing) previousInstall.noteServicesStart({ fs, path, stateRoot });
  sendStartupCopy();
  return true;
}

function isStartupSender(event) {
  return !closing && event.sender === window?.webContents && !window.isDestroyed() && event.sender.getURL() === startupURL;
}

function isWorkspaceDirectorySender(event, ownedWindow = window) {
  try {
    if (closing || workspaceDirectoryWindowClosing || !ownedWindow || ownedWindow !== window || ownedWindow.isDestroyed()) return false;
    const contents = ownedWindow.webContents;
    return event.sender === contents && !contents.isDestroyed()
      && event.senderFrame === contents.mainFrame
      && isFrontendPage(contents.getURL()) && isFrontendPage(event.senderFrame?.url);
  } catch { return false; }
}

function openUninstaller(event, ...args) {
  // This capability only opens our fixed confirmation window. It cannot take
  // a path or flags from a renderer, stop services, or authorize deletion.
  if (args.length || !isWorkspaceDirectorySender(event)) return Promise.resolve({ status: 'denied' });
  if (uninstallWindowProcess) return Promise.resolve({ status: 'already-open' });
  const executable = path.join(root, 'Uninstall-DeepSteam.exe');
  try {
    const entry = fs.lstatSync(executable);
    if (!entry.isFile() || entry.isSymbolicLink()
        || path.dirname(fs.realpathSync(executable)).toLowerCase() !== fs.realpathSync(root).toLowerCase()) {
      return Promise.resolve({ status: 'unavailable' });
    }
  } catch { return Promise.resolve({ status: 'unavailable' }); }
  return new Promise((resolve) => {
    try {
      // The native confirmation window needs only ordinary Windows paths, not
      // model keys, endpoint overrides, or other inherited provider settings.
      const env = {};
      const allowed = new Set(['systemroot', 'windir', 'path', 'pathext', 'temp', 'tmp', 'userprofile', 'appdata', 'localappdata', 'programdata', 'homedrive', 'homepath', 'comspec']);
      for (const [key, value] of Object.entries(process.env)) if (allowed.has(key.toLowerCase())) env[key] = value;
      // Pin the same root at the executable boundary. The bootstrap checks it
      // against its own location before creating the temporary worker.
      const child = spawn(executable, ['--uninstall-from-desktop', root], { cwd: root, env, windowsHide: true, stdio: 'ignore', shell: false });
      uninstallWindowProcess = child;
      const clear = () => { if (uninstallWindowProcess === child) uninstallWindowProcess = null; };
      child.once('error', () => { clear(); resolve({ status: 'failed' }); });
      child.once('exit', clear);
      child.once('spawn', () => { child.unref(); resolve({ status: 'opened' }); });
    } catch { uninstallWindowProcess = null; resolve({ status: 'failed' }); }
  });
}

async function pickWorkspaceDirectory(event) {
  if (!isWorkspaceDirectorySender(event) || workspaceDirectoryDialogPending) return null;
  const ownedWindow = window;
  workspaceDirectoryDialogPending = true;
  try {
    const words = currentWords();
    const result = await dialog.showOpenDialog(ownedWindow, {
      title: words.workspaceTitle,
      buttonLabel: words.workspaceButton,
      properties: ['openDirectory'],
    });
    // A dialog result cannot grant a capability to a newly navigated page or
    // a window that has started closing. Selection alone changes no files.
    if (!isWorkspaceDirectorySender(event, ownedWindow) || result.canceled || result.filePaths?.length !== 1) return null;
    const selected = result.filePaths[0];
    if (typeof selected !== 'string' || !path.isAbsolute(selected) || !fs.statSync(selected).isDirectory()) return null;
    const directory = path.normalize(selected);
    workspaceDirectoryGrants.set(directory.toLowerCase(), directory);
    return directory;
  } catch {
    return null;
  } finally {
    workspaceDirectoryDialogPending = false;
  }
}

async function openWorkspaceDirectory(event, value) {
  if (!isWorkspaceDirectorySender(event) || typeof value !== 'string' || !path.isAbsolute(value)) return false;
  // The renderer can only reopen a folder selected in this desktop lifetime.
  // A saved workspace from a previous session needs a fresh native selection.
  const directory = workspaceDirectoryGrants.get(path.normalize(value).toLowerCase());
  if (!directory) return false;
  try {
    if (!fs.statSync(directory).isDirectory()) return false;
    return (await shell.openPath(directory)) === '' && isWorkspaceDirectorySender(event);
  } catch { return false; }
}

async function openRegisteredWorkspaceDirectory(event, workspaceId) {
  if (!isWorkspaceDirectorySender(event) || typeof workspaceId !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(workspaceId)) return false;
  const ownedWindow = window;
  try {
    // This token belongs only to DeepSteam's service bridge. It is never sent
    // to the renderer, a model, an external server, or the application log.
    const token = fs.readFileSync(path.join(stateRoot, 'runtime', 'harness-state', 'control-token'), 'utf8').trim();
    if (!/^[A-Za-z0-9_-]{24,200}$/.test(token)) return false;
    const response = await loopbackFetch(`http://127.0.0.1:3791/api/harness/internal/workspaces/${encodeURIComponent(workspaceId)}`, {
      headers: { Authorization: `Bearer ${token}` }, redirect: 'error', signal: AbortSignal.timeout(5000),
    });
    if (!response.ok || Number(response.headers.get('content-length') || 0) > 65536) { await response.body?.cancel(); return false; }
    const body = await response.text();
    if (body.length > 65536) return false;
    const registration = JSON.parse(body);
    if (registration.workspace_id !== workspaceId || typeof registration.path !== 'string' || !path.isAbsolute(registration.path)) return false;
    if (!isWorkspaceDirectorySender(event, ownedWindow) || !fs.statSync(registration.path).isDirectory()) return false;
    return (await shell.openPath(path.normalize(registration.path))) === '' && isWorkspaceDirectorySender(event, ownedWindow);
  } catch { return false; }
}

async function openOfficial(value) {
  if (!isOfficialLink(value)) return false;
  return openExternalPage(value);
}
async function openExternalPage(value) {
  if (!isExternalPage(value)) return false;
  try { await shell.openExternal(value); return true; }
  catch {
    if (window && !window.isDestroyed()) { const words = currentWords(); dialog.showErrorBox(words.browserErrorTitle, words.browserErrorBody); }
    return false;
  }
}

// The first close asks once whether to keep DeepSteam in the tray or quit,
// remembers the answer, and points to the tray menu for changing it (18).
let closePromptOpen = false;
function askCloseAction() {
  if (closePromptOpen || !window || window.isDestroyed()) return;
  closePromptOpen = true;
  const owner = window;
  const words = currentWords();
  Promise.resolve().then(() => dialog.showMessageBox(owner, { type: 'question', title: words.closeTitle, message: words.closeMessage, detail: words.closeDetail,
    buttons: [words.closeKeep, words.closeQuit, words.closeCancel], defaultId: 0, cancelId: 2, noLink: true }))
    .then(({ response }) => {
      closePromptOpen = false;
      if (closing || owner !== window || owner.isDestroyed()) return;
      if (response === 0) { preferences.write({ close_action: 'tray' }); refreshTrayMenu(); owner.hide(); }
      else if (response === 1) { preferences.write({ close_action: 'quit' }); refreshTrayMenu(); requestQuit(); }
    })
    .catch(() => { closePromptOpen = false; if (!closing && owner === window && !owner.isDestroyed()) owner.hide(); });
}

function makeWindow() {
  const loginPlaceholders = new Set();
  workspaceDirectoryWindowClosing = false;
  window = new BrowserWindow({ ...sizeOnScreen({ width: 1320, height: 900 }, screen), minWidth: 860, minHeight: 480, title: 'DeepSteam', backgroundColor: '#1c1814', icon: path.join(__dirname, 'icon.png'), show: !startInBackground,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true, allowRunningInsecureContent: false } });
  window.setMenuBarVisibility(false);
  addEditMenu(window);
  let frontendErrors=0;
  window.webContents.on('console-message', (...args) => {
    const details=args[1];
    const level=typeof details==='object'?details.level:details;
    const message=typeof details==='object'?details.message:args[2];
    if(frontendErrors>=10 || !isFrontendPage(window?.webContents.getURL() || '') || !['error',3].includes(level))return;
    frontendErrors++;
    recordCaptionEvent('frontend_error',{message:String(message).replace(/https?:\/\/\S+/g,'[url]').slice(0,260)});
  });
  let rendererRestarts=[];
  window.webContents.on('render-process-gone',(_event,details)=>{
    recordCaptionEvent('renderer_gone',{reason:details.reason,exitCode:details.exitCode});
    // A crashed page would leave the learner's conversation blank. Reopen the
    // same local page (at most twice in two minutes); the chat reloads its
    // transcript and resubscribes to any turn still running on the server.
    if(closing||!window||window.isDestroyed()||details.reason==='clean-exit')return;
    const now=Date.now();
    rendererRestarts=rendererRestarts.filter(time=>now-time<120000);
    const url=window.webContents.getURL();
    if(rendererRestarts.length>=2||!isFrontendPage(url))return;
    rendererRestarts.push(now);
    const owner=window;
    setTimeout(()=>{ if(!closing&&owner===window&&!owner.isDestroyed()) void owner.loadURL(url).catch(()=>{}); },500);
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    // Existing provider cards reserve a blank popup before an async login
    // request. It never receives our preload or displays an external page.
    if (url === 'about:blank' && loginPlaceholders.size < 2) return { action: 'allow', overrideBrowserWindowOptions: { show: false, webPreferences: { sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true, preload: path.join(__dirname, 'oauth-placeholder.cjs') } } };
    if (isExternalPage(url)) void openExternalPage(url);
    else if (fileWindows.isFile(canonicalLocalPage(url))) fileWindows.open(canonicalLocalPage(url));
    else if (isLocalPage(url)) void window.loadURL(canonicalLocalPage(url));
    return { action: 'deny' };
  });
  window.webContents.on('did-create-window', (child) => {
    loginPlaceholders.add(child);
    child.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    const forward = (event, url) => {
      event.preventDefault();
      if (isExternalPage(url)) void openExternalPage(url);
      child.close();
    };
    child.webContents.on('will-navigate', forward);
    child.webContents.on('will-redirect', forward);
    const timeout = setTimeout(() => { if (!child.isDestroyed()) child.close(); }, 120000);
    child.on('closed', () => { clearTimeout(timeout); loginPlaceholders.delete(child); });
  });
  window.webContents.on('will-navigate', (event, url) => {
    const local = canonicalLocalPage(url);
    if (local === url) return;
    event.preventDefault();
    if (local) void window.loadURL(local);
    else if (isExternalPage(url)) void openExternalPage(url);
  });
  window.webContents.on('will-redirect', (event, url) => {
    const local = canonicalLocalPage(url);
    if (local === url) return;
    event.preventDefault();
    if (local) void window.loadURL(local);
  });
  // Electron checks a folder without naming the page's contents, so there the
  // origin decides. A page may read what the learner picks, never write to it.
  const mayReadPickedFolder = (contents, from, details) => (!contents || contents === window?.webContents) && isLocalPage(from) && details?.fileAccessType === 'readable';
  window.webContents.session.setPermissionRequestHandler((contents, permission, callback, details) => {
    // User-initiated lesson and video fullscreen is a local display action.
    // Automatic fullscreen and requests from external frames stay denied.
    // The copy buttons only write text, and only after a click.
    if (permission === 'fullscreen' || permission === 'clipboard-sanitized-write') return callback(contents === window?.webContents && isLocalPage(details.requestingUrl || contents.getURL()));
    // Reading a folder the learner has just picked, to import old conversations.
    if (permission === 'fileSystem') return callback(mayReadPickedFolder(contents, details.requestingUrl || contents.getURL(), details));
    if (contents !== window?.webContents || permission !== 'media' || !isLocalPage(details.requestingUrl || contents.getURL()) || !details.mediaTypes?.length || details.mediaTypes.some(type => type !== 'audio')) return callback(false);
    const words = currentWords();
    void dialog.showMessageBox(window, { type: 'question', title: words.micTitle, message: words.micMessage, detail: words.micDetail, buttons: [words.micDeny, words.micAllow], defaultId: 0, cancelId: 0 }).then(({ response }) => callback(response === 1)).catch(() => callback(false));
  });
  window.webContents.session.setPermissionCheckHandler((contents, permission, requestingOrigin, details) => permission === 'fileSystem'
    ? mayReadPickedFolder(contents, requestingOrigin, details)
    : ['media', 'fullscreen', 'clipboard-sanitized-write'].includes(permission) && contents === window?.webContents && isLocalPage(requestingOrigin));
  // Chromium refuses a whole user folder. Without an answer the page waits for good.
  window.webContents.session.on('file-system-access-restricted', (_event, _details, callback) => {
    const words = currentWords();
    void dialog.showMessageBox(window, { type: 'info', title: words.folderTitle, message: words.folderTitle, detail: words.folderBody })
      .then(() => callback('tryAgain')).catch(() => callback('deny'));
  });
  // Reached when a page objects to being left. Without an answer Electron keeps it.
  window.webContents.on('will-prevent-unload', (event) => {
    if (closing || explicitQuit || !window || window.isDestroyed() || !window.isVisible()
      || dialog.showMessageBoxSync(window, unsavedDialog()) === 0) event.preventDefault();
  });
  window.webContents.on('did-finish-load', () => { sendStartupCopy(); updateStartupStage(startupStage); sendStartupServices(); sendStartupFailure(); });
  window.webContents.on('dom-ready', sendStartupCopy);
  // Remember the learning page so the next launch can reopen it (17).
  window.webContents.on('did-navigate', (_event, url) => rememberRoute(url));
  window.webContents.on('did-navigate-in-page', (_event, url, isMainFrame) => { if (isMainFrame !== false) rememberRoute(url); });
  void window.loadFile(startupFile).catch((error) => recordStartupFailure('page_open', error));
  window.on('close', (event) => {
    if (tray && !explicitQuit && !closing) {
      // Nothing useful runs in the background until the services are up, so
      // a close during a start or after a failed start simply quits.
      const action = servicesStarted && !bootProblem ? preferences.read().close_action : 'quit';
      event.preventDefault();
      if (action === 'tray') { window.hide(); return; }
      if (action === 'quit') { requestQuit(); return; }
      askCloseAction();
      return;
    }
    workspaceDirectoryWindowClosing = true;
    storageMigrationAbort?.abort();
    for (const child of loginPlaceholders) if (!child.isDestroyed()) child.close();
  });
  window.on('query-session-end', () => { explicitQuit = true; });
  window.on('blur', currentWords);
  window.on('closed', () => { workspaceDirectoryGrants.clear(); fileWindows.close(); window = null; });
  return window;
}

// The startup language follows the learner's saved interface language, then
// the Windows display language (Chinese, English or Japanese).
function detectStartupLanguage() {
  let saved = null;
  for (const file of stateRoot ? [path.join(stateRoot, 'runtime', 'deeptutor-home', 'data', 'user', 'settings', 'interface.json'),
    path.join(stateRoot, 'data', 'deeptutor', 'user', 'settings', 'interface.json')] : []) {
    try { saved = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); break; } catch {}
  }
  let system = [];
  try { system = typeof app.getPreferredSystemLanguages === 'function' ? app.getPreferredSystemLanguages() : []; } catch {}
  try { if (!system.length && typeof app.getLocale === 'function') system = [app.getLocale()]; } catch {}
  return startupCopy.detectLanguage({ saved, system });
}

// The learner can change the interface language while DeepSteam runs. Menus,
// questions and the tray then follow the page without a restart.
function currentWords() {
  const now = detectStartupLanguage();
  if (now !== language) { language = now; refreshTrayMenu(); }
  return startupCopy.shellCopy(language);
}

// An unexpected main-process exception must never surface as Electron's raw
// error dialog. Record a fixed code; before the app page is open, show the
// calm startup failure with a retry instead.
let relaunchAfterStop = false;
let relaunchArguments = [];
if (typeof process.on === 'function') {
  const onMainProcessError = (error) => {
    recordStartupFailure('main_process', error);
    if (!closing && window && !window.isDestroyed() && window.webContents.getURL() === startupURL && !startupAttempt && !startupStage.startsWith('error-'))
      void showStartupFailure('error-services', 'main_process', error);
  };
  process.on('uncaughtException', onMainProcessError);
  process.on('unhandledRejection', onMainProcessError);
}

if (!app.requestSingleInstanceLock()) app.quit();
else if (process.argv.includes('--quit')) app.quit();
else {
  const { createDomesticMediaBridge } = require('./domestic-media.cjs');
  const domesticMedia = createDomesticMediaBridge({ WebContentsView, getWindow: () => window,
    getBilibiliSession: () => session.defaultSession,
    openBilibiliLogin: event => bilibiliBridge.openLogin(event),
    authorize: isWorkspaceDirectorySender,
    serviceRequest: async (route, options = {}) => {
      const token = fs.readFileSync(path.join(stateRoot, 'runtime', 'harness-state', 'control-token'), 'utf8').trim();
      if (!/^[A-Za-z0-9_-]{24,200}$/.test(token)) throw new Error('INTERNAL_SERVICE_UNAVAILABLE');
      const response = await loopbackFetch('http://127.0.0.1:8011' + route, {
        method: options.method || 'GET', redirect: 'error', signal: AbortSignal.timeout(15000),
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
        ...(options.body ? { body: JSON.stringify(options.body) } : {}) });
      if (!response.ok) { await response.body?.cancel(); throw new Error('INTERNAL_SERVICE_UNAVAILABLE'); }
      return response.json();
    } });
  ipcMain.handle('deepsteam:domestic-video', domesticMedia.handle);
  app.on('before-quit', domesticMedia.close);
  app.on('before-quit', fileWindows.close);
  if(process.argv.includes('--verify-video-quality'))app.whenReady().then(()=>{
    require('./video-quality-acceptance.cjs').run({BrowserWindow,WebContentsView,session,output:path.join(stateRoot,'logs','desktop','video-quality-acceptance.json')}).catch(()=>{});
  });
  const embeddedMedia = createEmbeddedMediaBridge({ getWindow: () => window, authorize: isWorkspaceDirectorySender, diagnostic: recordCaptionEvent });
  ipcMain.handle('deepsteam:bilibili-playback', embeddedMedia.playback);
  const bilibiliBridge = createBilibiliBridge({ BrowserWindow, getWindow: () => window,
    getSession: () => session.defaultSession, authorize: isWorkspaceDirectorySender,
    diagnostic: recordCaptionEvent,
    onAccountChange: domesticMedia.refreshBilibili,
    serviceRequest: async (route, options = {}) => {
      const token = fs.readFileSync(path.join(stateRoot, 'runtime', 'harness-state', 'control-token'), 'utf8').trim();
      if (!/^[A-Za-z0-9_-]{24,200}$/.test(token)) throw new Error('INTERNAL_SERVICE_UNAVAILABLE');
      const response = await loopbackFetch('http://127.0.0.1:8011' + route, {
        method: options.method || 'GET', redirect: 'error',
        signal: options.signal ? AbortSignal.any([options.signal, AbortSignal.timeout(options.method === 'POST' ? 25000 : 15000)]) : AbortSignal.timeout(15000),
        headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
        ...(options.body ? { body: JSON.stringify(options.body) } : {}) });
      recordCaptionEvent('internal_response', { http_status: response.status });
      if (!response.ok) { await response.body?.cancel(); throw new Error('INTERNAL_SERVICE_UNAVAILABLE'); }
      return response.json();
    } });
  for (const [channel, action] of [['deepsteam:bilibili-login', bilibiliBridge.openLogin], ['deepsteam:bilibili-signout', bilibiliBridge.signOut], ['deepsteam:bilibili-subtitles', bilibiliBridge.importSubtitles], ['deepsteam:bilibili-status', bilibiliBridge.sessionStatus]]) {
    ipcMain.handle(channel, async (event, options) => {
      recordCaptionEvent('bridge_request', { channel, authorized: isWorkspaceDirectorySender(event) });
      try {
        const result = await action(event, options);
        recordCaptionEvent('bridge_result', { channel, status: result.status });
        return result;
      } catch {
        recordCaptionEvent('bridge_result', { channel, status: 'request_failed' });
        return { status: 'request_failed' };
      }
    });
  }
  app.on('second-instance', (_event, args = []) => {
    // An installer or uninstaller waits for this; the learner has already agreed there.
    if (quitTargetsThisInstall(args)) requestQuit({ ask: false });
    // Opened again while the previous window is still stopping its services:
    // open a fresh window as soon as that stop finishes, instead of nothing.
    else if (closing) relaunchAfterStop = relaunchAfterStop || !args.includes('--background');
    else if (!args.includes('--background')) showMainWindow();
  });
  ipcMain.handle('deepsteam:open-official', (event, url) => isWorkspaceDirectorySender(event) && openOfficial(url));
  ipcMain.on('deepsteam:websocket-url', (event, value) => { event.returnValue = isWorkspaceDirectorySender(event) ? socketUrl(value) : null; });
  ipcMain.handle('deepsteam:pick-workspace-directory', pickWorkspaceDirectory);
  ipcMain.handle('deepsteam:open-workspace-directory', openWorkspaceDirectory);
  ipcMain.handle('deepsteam:open-registered-workspace-directory', openRegisteredWorkspaceDirectory);
  ipcMain.handle('deepsteam:open-uninstaller', openUninstaller);
  const learnerNotice = createLearnerNotice({ getWindow: () => window, getTray: () => tray });
  ipcMain.handle('deepsteam:learner-notice', (event, message) => isWorkspaceDirectorySender(event) && learnerNotice(message));
  ipcMain.handle('deepsteam:retry-startup', (event) => {
    if (!isStartupSender(event) || startupAttempt || !startupStage.startsWith('error-')) return false;
    if (bootProblem) {
      // Paths are fixed when the process starts; a repaired install or a
      // reconnected data drive is picked up by a fresh launch.
      if (typeof app.relaunch === 'function') { app.relaunch(); app.exit(0); return true; }
      return false;
    }
    void startStartup();
    return true;
  });
  ipcMain.handle('deepsteam:copy-startup-details', (event) => {
    if (!isStartupSender(event) || !lastFailure || !clipboard) return false;
    try {
      clipboard.writeText(supportText(lastFailure.report, { stage: lastFailure.stage, phaseCode: lastFailure.code, at: lastFailure.at,
        version: typeof app.getVersion === 'function' ? app.getVersion() : null, platform: process.platform, release: os.release() }));
      return true;
    } catch { return false; }
  });
  // The startup page asks once, before its first paint, so it never flashes
  // in a language other than the learner's. Wording only, startup page only.
  ipcMain.on('deepsteam:startup-copy-now', (event) => {
    let allowed = false;
    try { allowed = !closing && event.sender === window?.webContents && !window.isDestroyed() && (event.senderFrame?.url || event.sender.getURL()) === startupURL; } catch {}
    event.returnValue = allowed ? startupWording() : null;
  });
  ipcMain.handle('deepsteam:open-startup-logs', async (event) => {
    if (!isStartupSender(event) || !projectLogs) return false;
    try { return (await shell.openPath(projectLogs)) === ''; } catch { return false; }
  });
  app.whenReady().then(async () => {
    language = detectStartupLanguage();
    if (bootProblem) {
      makeWindow();
      // No services and no tray on this path: a login autostart
      // (--background) would otherwise leave an invisible process. The
      // learner sees what is wrong and can quit from the window.
      if (startInBackground) showMainWindow();
      await startStartup();
      return;
    }
    // Existing installations reuse chunk URLs. Clear only the HTTP cache
    // once. A locked cache or read-only marker must never strand startup.
    const cacheVersionFile = path.join(stateRoot, 'runtime', 'video-follow-cache-version');
    let assetVersion;
    let timer;
    try {
      assetVersion = await Promise.race([
        frontendCacheVersion(),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject({ code: 'ASSET_SCAN_TIMEOUT' }), 2500);
        }),
      ]);
    } catch (error) {
      recordStartupFailure('asset_cache', error);
    } finally {
      clearTimeout(timer);
    }
    try {
      if (!assetVersion || !fs.existsSync(cacheVersionFile) || fs.readFileSync(cacheVersionFile, 'utf8') !== assetVersion) {
        await Promise.race([
          session.defaultSession.clearCache(),
          new Promise((_, reject) => {
            timer = setTimeout(() => reject({ code: 'CACHE_TIMEOUT' }), 3000);
          }),
        ]);
        if (assetVersion) fs.writeFileSync(cacheVersionFile, assetVersion);
      }
    } catch (error) {
      recordStartupFailure('asset_cache', error);
    } finally {
      clearTimeout(timer);
    }
    installApplicationTransport();
    makeWindow();
    try {
      bilibiliBridge.observeSessionChanges(() => {
        if (window && !window.isDestroyed() && isFrontendPage(window.webContents.getURL()))
          window.webContents.send('deepsteam:bilibili-session-changed');
      });
    } catch (error) {
      recordStartupFailure('video_observer', error);
    }
    createTray();
    await startStartup();
  });
  app.on('window-all-closed', () => { if (!tray || explicitQuit) app.quit(); });
  app.on('before-quit', (event) => {
    explicitQuit = true;
    if (stopped) return;
    event.preventDefault();
    if (closing) return;
    closing = true;
    clearStartupSlowTimer();
    storageMigrationAbort?.abort();
    cancelPageLoad?.();
    if (window && !window.isDestroyed()) window.webContents.stop();
    // Disappear at once; stopping the local services continues in the background.
    if (window && !window.isDestroyed()) window.hide();
    tray?.destroy();
    tray = null;
    // Wait for any in-progress start to record its ownership before cleanup.
    const wait = Promise.allSettled([startupAttempt, serviceWatch.stop()]);
    void wait.catch(() => {}).then(() => (bootProblem ? null : runLifecycle('stop-owned'))).catch(() => {}).finally(() => {
      stopped = true;
      tray?.destroy();
      tray = null;
      if (relaunchAfterStop && typeof app.relaunch === 'function') {
        try { app.relaunch({ args: process.argv.slice(1).filter(item => item !== '--background' && item !== '--quit' && item !== previousInstall.RELAUNCH_FLAG).concat(relaunchArguments) }); } catch {}
      }
      app.quit();
    });
  });
}
