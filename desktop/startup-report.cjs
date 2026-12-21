'use strict';

// Startup report from scripts/desktop_runtime.py, re-validated here before
// any of it reaches the startup window or the clipboard. Only fixed codes,
// service names, ports, an executable's file name and an install-relative
// file name survive; anything else in the file is dropped.

const REASONS = new Set(['ok', 'port_in_use', 'service_exited', 'service_start_failed', 'timeout', 'missing_runtime',
  'permission_denied', 'file_locked', 'disk_full', 'lifecycle_busy', 'cancelled', 'unknown']);
const SERVICES = new Set(['portal', 'deeptutor_api', 'deeptutor_ui', 'openmaic', 'renderer', 'harness']);
const STATES = new Set(['port_in_use', 'exited', 'not_ready', 'not_started']);
const HOLDER_KINDS = new Set(['deepsteam', 'other']);
const HOLDER = /^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,63}$/;
const RELATIVE_FILE = /^(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9 ._/-]{0,159}$/;
const CODE = /^[A-Z][A-Z0-9_]{0,39}$/;

function readReport(value, { claim, attempt } = {}) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  if (value.version !== 1 || (claim && value.claim !== claim) || (attempt && value.attempt !== attempt)) return null;
  const reason = REASONS.has(value.reason) ? value.reason : 'unknown';
  const services = [];
  for (const row of Array.isArray(value.services) ? value.services.slice(0, 8) : []) {
    if (!row || !SERVICES.has(row.service) || !Number.isInteger(row.port) || row.port < 1 || row.port > 65535) continue;
    const item = { service: row.service, port: row.port, state: STATES.has(row.state) ? row.state : 'not_ready' };
    if (HOLDER_KINDS.has(row.holder_kind)) item.holder_kind = row.holder_kind;
    if (typeof row.holder === 'string' && HOLDER.test(row.holder)) item.holder = row.holder;
    services.push(item);
  }
  const report = { reason, services, ok: value.ok === true && reason === 'ok' };
  if (typeof value.file === 'string' && RELATIVE_FILE.test(value.file) && !value.file.startsWith('/')) report.file = value.file;
  if (Array.isArray(value.codes)) report.codes = value.codes.filter(code => typeof code === 'string' && CODE.test(code)).slice(0, 6);
  if (Number.isFinite(value.elapsed_seconds) && value.elapsed_seconds >= 0) report.elapsed_seconds = Math.round(value.elapsed_seconds * 10) / 10;
  return report;
}

// Plain text for "copy details". It holds codes and versions for support,
// never a user path, account, key, URL or log line.
function supportText(report, { stage, phaseCode, version, platform, release, at } = {}) {
  const lines = ['DeepSteam startup details', `Time: ${at || new Date().toISOString()}`];
  if (version) lines.push(`Version: ${version}`);
  if (platform) lines.push(`System: ${platform}${release ? ' ' + release : ''}`);
  if (stage) lines.push(`Stage: ${stage}`);
  if (report?.reason) lines.push(`Reason: ${report.reason}`);
  if (phaseCode) lines.push(`Code: ${phaseCode}`);
  for (const row of report?.services || []) {
    const holder = row.holder || row.holder_kind ? ` (held by ${row.holder || 'unknown'}${row.holder_kind ? ', ' + row.holder_kind : ''})` : '';
    lines.push(`Service: ${row.service} port ${row.port} ${row.state}${holder}`);
  }
  if (report?.file) lines.push(`File: ${report.file}`);
  if (report?.codes?.length) lines.push(`Signals: ${report.codes.join(', ')}`);
  if (Number.isFinite(report?.elapsed_seconds)) lines.push(`Elapsed: ${report.elapsed_seconds} s`);
  return lines.join('\n');
}

module.exports = { readReport, supportText };
