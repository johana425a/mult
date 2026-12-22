'use strict';

// Learner-facing startup, close, tray and dialog wording in every language
// the app offers (the classroom's twelve). Pure data and functions: no
// Electron, file or network access beyond reading the packaged wording, so
// the main process, the tests and the support text all share one source.
// Nothing here repeats a raw error, a path outside the install, or a token.
// The wording lives in startup-locales.json, one entry per language.

const LOCALES = require('./startup-locales.json');

const LANGUAGES = Object.freeze(['en', 'zh', 'zh-TW', 'ja', 'ko', 'de', 'fr', 'es', 'pt', 'ru', 'vi', 'ar'].filter(code => LOCALES[code]));
const RTL = new Set(['ar']);

const deepFreeze = value => { if (value && typeof value === 'object') { Object.values(value).forEach(deepFreeze); Object.freeze(value); } return value; };
const pick = part => deepFreeze(Object.fromEntries(LANGUAGES.map(code => [code, LOCALES[code][part]])));
const SERVICE_NAMES = pick('serviceNames');
// Static splash text. Keys match data-i18n attributes in starting.html.
const SPLASH = pick('splash');
const FAILURES = pick('failures');
const SHELL = pick('shell');

// Windows and the apps name languages as BCP 47 tags (zh-Hans-CN, pt-BR...).
// Traditional Chinese regions and scripts map to zh-TW; every other tag maps
// to its primary language when DeepSteam has wording for it.
function normalizeLanguage(value) {
  if (typeof value !== 'string') return null;
  const code = value.trim().toLowerCase().replaceAll('_', '-');
  const named = { chinese: 'zh', english: 'en', japanese: 'ja' }[code];
  if (named) return named;
  const parts = code.split('-');
  if (parts[0] === 'zh') return parts.some(part => ['tw', 'hk', 'mo', 'hant'].includes(part)) && LANGUAGES.includes('zh-TW') ? 'zh-TW' : 'zh';
  return LANGUAGES.includes(parts[0]) ? parts[0] : null;
}

// The language the learner chose in the app wins (interface.json, en/zh).
// Before any choice exists, follow the Windows display languages in order,
// then English.
function detectLanguage({ saved, system = [], fallback = 'en' } = {}) {
  const chosen = saved && typeof saved === 'object' ? normalizeLanguage(saved.language) : null;
  if (chosen) return chosen;
  for (const item of Array.isArray(system) ? system : []) {
    const value = normalizeLanguage(item);
    if (value) return value;
  }
  return LANGUAGES.includes(fallback) ? fallback : 'en';
}

function fill(template, values) {
  return template.replace(/\{(\w+)\}/g, (_match, key) => (values[key] ?? ''));
}

function joinNames(names, language) {
  if (!names.length) return '';
  if (language === 'ja') return names.join('・');
  if (language === 'zh' || language === 'zh-TW') return names.join('、');
  try { return new Intl.ListFormat(language, { style: 'long', type: 'conjunction' }).format(names); }
  catch { return names.join(', '); }
}

function direction(language) {
  return RTL.has(language) ? 'rtl' : 'ltr';
}

const FAILURE_KINDS = new Set(['port_in_use', 'service_exited', 'service_start_failed', 'timeout', 'missing_runtime', 'permission_denied', 'file_locked', 'disk_full', 'lifecycle_busy', 'unknown', 'page', 'cleanup', 'boot_install', 'boot_storage']);

// report is already validated by the main process. Returns plain strings only.
function describeFailure(report, language) {
  const lang = LANGUAGES.includes(language) ? language : 'en';
  const copy = FAILURES[lang];
  const reason = FAILURE_KINDS.has(report?.reason) ? report.reason : 'unknown';
  const services = Array.isArray(report?.services) ? report.services : [];
  const names = [...new Set(services.map(item => SERVICE_NAMES[lang][item.service]).filter(Boolean))];
  const serviceText = joinNames(names, lang) || SERVICE_NAMES[lang].portal;
  const ports = [...new Set(services.map(item => item.port).filter(Number.isInteger))].join(', ');
  const entry = copy[reason];
  if (reason === 'port_in_use') {
    const held = services.find(item => item.holder_kind) || {};
    const holder = held.holder_kind === 'deepsteam' ? copy.holder_deepsteam
      : held.holder ? fill(copy.holder_named, { name: held.holder }) : copy.holder_unknown;
    return { title: entry.title, cause: fill(entry.cause, { services: serviceText, ports, holder }),
      fix: held.holder_kind === 'deepsteam' ? entry.fix_deepsteam : fill(entry.fix_other, { holder }), kept: copy.kept };
  }
  const values = { services: serviceText, file: report?.file || 'DeepSteam' };
  const title = fill(entry.title, values);
  // A title may open with a service name ("{services} stopped..."); start it
  // with a capital letter where the script has one.
  return { title: title.charAt(0).toLocaleUpperCase(lang) + title.slice(1),
    cause: fill(entry.cause, values), fix: entry.fix, kept: copy.kept };
}

function splashCopy(language) {
  return SPLASH[LANGUAGES.includes(language) ? language : 'en'];
}

function shellCopy(language) {
  return SHELL[LANGUAGES.includes(language) ? language : 'en'];
}

module.exports = { LANGUAGES, SERVICE_NAMES, SPLASH, FAILURES, SHELL, normalizeLanguage, detectLanguage, describeFailure, splashCopy, shellCopy, direction };
