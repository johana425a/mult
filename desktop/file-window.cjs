'use strict';

// A picture or document that the app opens "in a new window" gets a window of
// its own. In the main window it would take the place of the conversation, and
// a bare file has no button that leads back.
//
// Such a window shows one file and has no authority: no preload, no request
// except reading that file again, and no script of the file itself. Scripting
// stays on in the window because Chromium's PDF viewer needs it; every other
// kind of file is therefore served to it with a sandbox policy.
const FILE_HEADER = 'x-deepsteam-file-window';

/** The size that is wanted, or as much of it as the screen has beside the taskbar.
 *
 * A laptop with 1366 x 768 at 125 % has 566 px for a window. One that is higher
 * has the box for the next question below the edge of the screen. */
function sizeOnScreen(wanted, screen) {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  return { width: Math.min(wanted.width, width), height: Math.min(wanted.height, height) };
}

function createFileWindows({ BrowserWindow, screen, applicationOrigin, isExternalPage, openExternalPage, icon, onOpen = () => {} }) {
  const opened = new Map(); // contents id -> { url, window }
  const plain = (url) => String(url).split('#')[0];

  function isFile(url) {
    try { return applicationOrigin(url) !== null && /^\/(?:api|files)\//.test(new URL(url).pathname); } catch { return false; }
  }

  function open(url) {
    const again = [...opened.values()].find((entry) => entry.url === plain(url));
    if (again) { again.window.show(); again.window.focus(); return; }
    const window = new BrowserWindow({ ...sizeOnScreen({ width: 1000, height: 760 }, screen), minWidth: 480, minHeight: 360, title: 'DeepSteam', icon, show: false,
      webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, webSecurity: true, plugins: true } });
    window.setMenuBarVisibility(false);
    onOpen(window);
    const contents = window.webContents;
    opened.set(contents.id, { url: plain(url), window });
    const { id } = contents;
    window.on('closed', () => opened.delete(id));
    const leave = (event, target) => { event.preventDefault(); if (isExternalPage(target)) void openExternalPage(target); };
    contents.on('will-navigate', leave);
    contents.on('will-redirect', leave);
    contents.setWindowOpenHandler(({ url: target }) => { if (isExternalPage(target)) void openExternalPage(target); return { action: 'deny' }; });
    // A file that is only downloaded never shows its empty window.
    contents.once('did-finish-load', () => { if (!window.isDestroyed()) window.show(); });
    void window.loadURL(url).catch(() => {
      const entry = opened.get(id);
      if (entry && !entry.downloading && !window.isDestroyed()) window.destroy();
    });
  }

  function downloading(contents, item) {
    const entry = contents && opened.get(contents.id);
    if (!entry) return;
    entry.downloading = true;
    item.once('done', () => { if (!entry.window.isDestroyed()) entry.window.destroy(); });
  }

  /** Only the opened file itself may be requested by its window. */
  function allows(details) {
    const entry = opened.get(details.webContentsId);
    return Boolean(entry) && details.method === 'GET' && plain(details.url) === entry.url;
  }

  function requestHeaders(details) {
    return { ...details.requestHeaders, origin: applicationOrigin(details.url), [FILE_HEADER]: '1' };
  }

  /** The answer as its window may show it. */
  function present(request, response) {
    if (!request.headers.get(FILE_HEADER)) return response;
    if (/^application\/pdf\b/i.test(response.headers.get('content-type') || '')) return response;
    const headers = new Headers(response.headers);
    headers.set('content-security-policy', 'sandbox');
    headers.set('x-content-type-options', 'nosniff');
    return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
  }

  function close() { for (const { window } of [...opened.values()]) if (!window.isDestroyed()) window.destroy(); }

  return { isFile, open, allows, requestHeaders, present, downloading, close };
}

module.exports = { createFileWindows, sizeOnScreen };
