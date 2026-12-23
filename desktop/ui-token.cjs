'use strict';

// DeepSteam 2026-12-21 (ADR-0017): a per-launch value that proves a portal
// request came from this app's own renderer. The main process adds it to
// deepsteam://portal requests; the portal reads it from the protected
// harness-state folder. It is never placed in renderer storage, URLs or logs.
const fs = require('node:fs');
const path = require('node:path');
const { randomBytes } = require('node:crypto');
const { replaceFile } = require('./replace-file.cjs');

const UI_TOKEN_HEADER = 'x-deepsteam-ui-token';
const UI_TOKEN_FILE = 'desktop-ui-token';

function createUiToken() {
  return randomBytes(32).toString('base64url');
}

function uiTokenPath(stateRoot) {
  return path.join(stateRoot, 'runtime', 'harness-state', UI_TOKEN_FILE);
}

function publishUiToken(stateRoot, token) {
  if (!/^[A-Za-z0-9_-]{32,200}$/.test(token)) throw Object.assign(new Error('Invalid desktop UI token'), { code: 'UI_TOKEN_INVALID' });
  const target = uiTokenPath(stateRoot);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  const temporary = `${target}.${process.pid}.${randomBytes(6).toString('hex')}.tmp`;
  try {
    fs.writeFileSync(temporary, token, { encoding: 'utf8', mode: 0o600 });
    replaceFile(fs, temporary, target);
  } finally {
    try { fs.unlinkSync(temporary); } catch {}
  }
  return target;
}

module.exports = { UI_TOKEN_HEADER, UI_TOKEN_FILE, createUiToken, uiTokenPath, publishUiToken };
