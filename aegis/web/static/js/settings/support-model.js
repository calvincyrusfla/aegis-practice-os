// Pure helpers for Settings → Support access (no DOM; docs/api-support-sessions.md). Nothing here
// ever returns the text "null", "undefined" or "None". Instants are shown in the firm time zone.

import { errorMessage, text, todayIn, when } from './portal-model.js';

export { errorMessage, text, todayIn, when };

export const MANAGING_PARTNER = 'MANAGING_PARTNER';
export const VIEW_AUDIT_LOG = 'view_audit_log';
export const ACTIVITY_LIMIT = 200;
export const STATUSES = ['REQUESTED', 'APPROVED', 'DENIED', 'ENDED', 'EXPIRED'];

const STATUS_LABELS = {
  REQUESTED: 'Waiting for your answer',
  APPROVED: 'Running',
  DENIED: 'Denied',
  ENDED: 'Ended',
  EXPIRED: 'Expired',
};

const KIND_LABELS = {
  SIGN_IN: 'Signed in',
  SIGN_IN_FAILED: 'Failed sign-in',
  SIGN_OUT: 'Signed out',
  SETTINGS_CHANGE: 'Changed a setting',
  SUPPORT_REQUESTED: 'Asked for a support session',
  SUPPORT_APPROVED: 'Support session approved',
  SUPPORT_DENIED: 'Support session denied',
  SUPPORT_ENDED: 'Support session ended',
  SUPPORT_EXPIRED: 'Support session expired',
  DATA_VIEW: 'Viewed client data',
};

export const KIND_KEYS = Object.keys(KIND_LABELS);

/** True when the signed-in user holds the managing partner role. */
export function isManagingPartner(me) {
  const roles = Array.isArray(me?.role_keys) ? me.role_keys : [];
  return roles.includes(MANAGING_PARTNER);
}

/** Managing partners and holders of view_audit_log can read the technician activity log. */
export function canReadActivity(me) {
  const permissions = Array.isArray(me?.permissions) ? me.permissions : [];
  return isManagingPartner(me) || permissions.includes(VIEW_AUDIT_LOG);
}

/** Whether the Support access tab is shown at all. */
export function canSeeSupport(me) {
  return isManagingPartner(me) || canReadActivity(me);
}

export function statusLabel(status) {
  return STATUS_LABELS[text(status).toUpperCase()] ?? text(status, 'Unknown');
}

export function kindLabel(kind) {
  return KIND_LABELS[text(kind).toUpperCase()] ?? text(kind, 'Activity');
}

/** Kind filter options, "All activity" first. */
export function kindOptions() {
  const kinds = KIND_KEYS.map((value) => ({ value, label: kindLabel(value) }));
  return [{ value: '', label: 'All activity' }, ...kinds];
}

function plural(n, word) {
  return n + ' ' + word + (n === 1 ? '' : 's');
}

/** 120 -> '2 hours', 90 -> '1 hour 30 minutes', 45 -> '45 minutes'; '' when not a length. */
export function minutesLabel(minutes) {
  const n = Math.floor(Number(minutes));
  if (!Number.isFinite(n) || n <= 0) return '';
  const hours = Math.floor(n / 60);
  const rest = n % 60;
  if (hours === 0) return plural(rest, 'minute');
  if (rest === 0) return plural(hours, 'hour');
  return plural(hours, 'hour') + ' ' + plural(rest, 'minute');
}

/** Time left until an ISO instant: '1 hour 5 minutes left', 'Less than a minute left', 'Time is up'. */
export function timeLeft(expiresAt, now = new Date()) {
  const raw = text(expiresAt);
  if (!raw) return '';
  const end = new Date(raw).getTime();
  const at = now instanceof Date ? now.getTime() : Number(now);
  if (Number.isNaN(end) || Number.isNaN(at)) return '';
  const ms = end - at;
  if (ms <= 0) return 'Time is up';
  const minutes = Math.floor(ms / 60000);
  if (minutes < 1) return 'Less than a minute left';
  return minutesLabel(minutes) + ' left';
}

function idPart(value) {
  return encodeURIComponent(text(value));
}

/** '/api/support-sessions', with ?status= when a known status is given. */
export function sessionsPath(status) {
  const upper = text(status).toUpperCase();
  return '/api/support-sessions' + (STATUSES.includes(upper) ? '?status=' + upper : '');
}

/** action is approve, deny or end. */
export function sessionActionPath(sessionId, action) {
  return '/api/support-sessions/' + idPart(sessionId) + '/' + action;
}

/** '/api/technician-activity?limit=200' plus kind when a known kind is chosen. */
export function activityPath(kind, limit = ACTIVITY_LIMIT) {
  const n = Math.min(1000, Math.max(1, Math.floor(Number(limit)) || ACTIVITY_LIMIT));
  const upper = text(kind).toUpperCase();
  const params = [];
  if (KIND_KEYS.includes(upper)) params.push('kind=' + upper);
  params.push('limit=' + n);
  return '/api/technician-activity?' + params.join('&');
}

/** Sessions split into pending requests, running sessions and past sessions, in the order given. */
export function splitSessions(sessions) {
  const out = { pending: [], approved: [], past: [] };
  for (const session of Array.isArray(sessions) ? sessions : []) {
    const status = text(session?.status).toUpperCase();
    if (status === 'REQUESTED') out.pending.push(session);
    else if (status === 'APPROVED') out.approved.push(session);
    else out.past.push(session);
  }
  return out;
}

/** Safe fields for one support session. */
export function sessionRow(session, zone, now = new Date()) {
  const status = text(session?.status).toUpperCase();
  const decidedBy = text(session?.decided_by_name);
  const endedAt = when(session?.ended_at, zone);
  const expiresAt = when(session?.expires_at, zone);
  let outcome = '';
  if (status === 'DENIED') outcome = decidedBy ? 'Denied by ' + decidedBy : 'Denied';
  else if (status === 'ENDED') outcome = endedAt ? 'Ended ' + endedAt : 'Ended early';
  else if (status === 'EXPIRED') outcome = expiresAt ? 'Expired ' + expiresAt : 'Expired';
  return {
    id: text(session?.session_id),
    technician: text(session?.technician_name, 'Your technician'),
    reason: text(session?.reason, 'No reason given.'),
    minutes: Boolean(minutesLabel(session?.requested_minutes)),
    length: minutesLabel(session?.requested_minutes) || 'Length not given',
    requested: when(session?.requested_at, zone),
    status,
    statusLabel: statusLabel(status),
    decidedBy,
    decidedAt: when(session?.decided_at, zone),
    note: text(session?.decision_note),
    startsAt: when(session?.starts_at, zone),
    endsAt: expiresAt,
    left: status === 'APPROVED' ? timeLeft(session?.expires_at, now) : '',
    outcome,
  };
}

/** Safe fields for one technician activity row. */
export function activityRow(row, zone) {
  return {
    id: text(row?.activity_id),
    when: when(row?.occurred_at, zone),
    technician: text(row?.technician_name, 'Unknown technician'),
    sessionId: text(row?.session_id),
    kind: text(row?.kind).toUpperCase(),
    kindLabel: kindLabel(row?.kind),
    detail: text(row?.detail),
    path: text(row?.path),
  };
}

/**
 * Group activity for display, keeping the newest-first order: DATA_VIEW rows with a session id are
 * gathered into one {type: 'group'} entry per session, placed where its newest row was; every other
 * row is {type: 'row', row}. Rows come in as returned by the API.
 */
export function groupActivity(rows, zone) {
  const out = [];
  const groups = new Map();
  for (const item of Array.isArray(rows) ? rows : []) {
    const row = activityRow(item, zone);
    if (row.kind !== 'DATA_VIEW' || !row.sessionId) {
      out.push({ type: 'row', row });
      continue;
    }
    let group = groups.get(row.sessionId);
    if (!group) {
      group = { type: 'group', sessionId: row.sessionId, technician: row.technician, rows: [] };
      groups.set(row.sessionId, group);
      out.push(group);
    }
    group.rows.push(row);
  }
  for (const group of groups.values()) {
    group.count = group.rows.length;
    group.newest = group.rows[0].when;
    group.oldest = group.rows[group.rows.length - 1].when;
    group.summary = group.technician + ' viewed ' + plural(group.count, 'client-data screen')
      + ' during one support session';
  }
  return out;
}

/** Banner text for running sessions, or '' when none is running. */
export function bannerText(sessions, zone) {
  const running = splitSessions(sessions).approved;
  if (running.length === 0) return '';
  const row = sessionRow(running[0], zone);
  const until = row.endsAt ? ' until ' + row.endsAt : '';
  return 'Support session running: ' + row.technician + ' can view client data' + until + '.';
}
