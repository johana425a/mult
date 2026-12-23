'use strict';

// Shown when a page is opened in the seconds in which its service is started
// again (ADR 0025, ADR 0066). It replaces the page that was on the screen, so
// it speaks the learner's language and opens the wanted page by itself.

const { direction, shellCopy } = require('./startup-copy.cjs');

const LOOK_AGAIN_MS = 1500;
const SLOW_MS = 60000;

const STYLE = `
  :root { color-scheme: dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #1c1814; color: #efe5d8;
    font: 15px/1.8 "Segoe UI", "Microsoft YaHei UI", system-ui, sans-serif; }
  main { max-width: 420px; padding: 24px; text-align: center; text-wrap: balance; }
  h1 { margin: 0 0 10px; font: 400 24px/1.4 Georgia, "Times New Roman", serif; }
  p { margin: 0 0 10px; color: #a6998a; }`;

// The transport answers 503 for as long as nothing listens.
const SCRIPT = `
  setTimeout(() => { document.getElementById('slow').hidden = false; }, ${SLOW_MS});
  async function look() {
    try {
      const answer = await fetch(location.href, { method: 'HEAD', cache: 'no-store' });
      if (answer.status !== 503) return location.reload();
    } catch {}
    setTimeout(look, ${LOOK_AGAIN_MS});
  }
  setTimeout(look, ${LOOK_AGAIN_MS});`;

const escape = text => text.replace(/[&<>]/g, sign => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[sign]);

/** A request for a page, not for data or a script of a page. */
function asksForPage(request) {
  return request.method === 'GET' && (request.headers.get('accept') || '').includes('text/html');
}

function waitingPage(language) {
  const words = shellCopy(language);
  const html = `<!doctype html>
<html lang="${escape(language)}" dir="${direction(language)}">
<head><meta charset="utf-8"><title>DeepSteam</title><style>${STYLE}</style></head>
<body><main role="status">
<h1>${escape(words.waitTitle)}</h1>
<p>${escape(words.waitBody)}</p>
<p id="slow" hidden>${escape(words.waitSlow)}</p>
</main><script>${SCRIPT}</script></body>
</html>`;
  return new Response(html, { status: 503, headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' } });
}

module.exports = { asksForPage, waitingPage };
