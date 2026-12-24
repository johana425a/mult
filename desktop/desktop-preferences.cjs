'use strict';

// Small per-install desktop preferences: what closing the window does, the
// last learning page (and when it was open), and whether the last launch
// found a usable model.
// Stored beside the Electron profile; it holds no credential, account or
// message text. A damaged file reads as "no preference" and is rewritten.

const path = require('node:path');
const { replaceFile } = require('./replace-file.cjs');

const FILE_NAME = 'desktop-preferences.json';
const CLOSE_ACTIONS = new Set(['tray', 'quit']);
// Pages that must never be reopened by themselves: sign-in and connection
// flows, one-time hand-offs, administration and internal documents.
const EXCLUDED = [/^\/connect(?:\/|$)/, /^\/login(?:\/|$)/, /^\/register(?:\/|$)/, /^\/handoff(?:\/|$)/,
  /^\/session-handoff(?:\/|$)/, /^\/admin(?:\/|$)/, /^\/avatar-preview(?:\/|$)/, /^\/__/, /oauth|callback|authoriz/i];

function safeRoute(value) {
  if (typeof value !== 'string' || value.length > 600 || /\/\.\.?(?:[/?#]|$)/.test(value)) return null;
  let target;
  try { target = new URL(value, 'deepsteam://app/'); } catch { return null; }
  if (target.protocol !== 'deepsteam:' || target.host !== 'app' || target.username || target.password) return null;
  const route = target.pathname;
  if (!/^\/[A-Za-z0-9/_\-.%~]{0,300}$/.test(route) || route.includes('..') || route.includes('//')) return null;
  if (EXCLUDED.some(pattern => pattern.test(route))) return null;
  const query = /^\?[A-Za-z0-9_\-=&%.~+]{1,300}$/.test(target.search) && !/token|key|secret|code=|state=/i.test(target.search) ? target.search : '';
  return route + query;
}

function validTime(value) {
  return Number.isFinite(value) && value > 0 ? value : null;
}

// Local calendar day, the learner's own clock.
function sameDay(a, b) {
  if (!Number.isFinite(a) || !Number.isFinite(b)) return false;
  return new Date(a).toDateString() === new Date(b).toDateString();
}

function createPreferences({ fs, folder }) {
  const file = path.join(folder, FILE_NAME);
  let cache = null;
  function read() {
    if (cache) return cache;
    let value = {};
    try { value = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); } catch {}
    if (!value || typeof value !== 'object' || Array.isArray(value)) value = {};
    cache = {
      close_action: CLOSE_ACTIONS.has(value.close_action) ? value.close_action : null,
      last_route: safeRoute(value.last_route),
      last_route_at: validTime(value.last_route_at),
      model_ready: value.model_ready === true,
    };
    return cache;
  }
  function write(changes) {
    const next = { ...read(), ...changes };
    if (!CLOSE_ACTIONS.has(next.close_action)) next.close_action = null;
    next.last_route = safeRoute(next.last_route);
    next.last_route_at = validTime(next.last_route_at);
    next.model_ready = next.model_ready === true;
    cache = next;
    // Write a sibling first so a crash never leaves a half-written file.
    const pending = `${file}.${process.pid || 0}.tmp`;
    try {
      fs.mkdirSync(folder, { recursive: true });
      fs.writeFileSync(pending, JSON.stringify({ version: 1, ...next }), 'utf8');
      replaceFile(fs, pending, file);
      return true;
    } catch {
      try { fs.unlinkSync?.(pending); } catch {}
      return false;
    }
  }
  return { file, read, write };
}

// A cheap local read of the portal's connection summary (no model request).
// true: a usable model is configured; false: the learner must connect one;
// null: the answer is unknown (the caller keeps its previous knowledge).
function modelUsable(connection) {
  if (!connection || typeof connection !== 'object') return null;
  if (connection.available === false) return false;
  // A custom API or a local model chosen on purpose is the learner's own setup.
  if (connection.selection_source === 'override') return true;
  if (connection.selection === 'native') return connection.available === true;
  if (connection.selection === 'current') return connection.text?.verified === true;
  if (connection.selection === 'custom') return true;
  if (connection.selection === 'unconfigured') return false;
  return null;
}

// A new day opens on Today (ADR 0020): due reviews and the next concept.
// Within the same day, the app reopens the page the learner left.
function chooseStartRoute({ usable, preferences, now = Date.now() }) {
  const previous = preferences?.last_route || null;
  if (usable === false) return '/connect';
  if (usable === true || (usable === null && preferences?.model_ready === true)) {
    return previous && sameDay(preferences?.last_route_at, now) ? previous : '/today';
  }
  return '/connect';
}

module.exports = { FILE_NAME, safeRoute, createPreferences, modelUsable, chooseStartRoute, sameDay };
