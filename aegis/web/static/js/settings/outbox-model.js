// Pure helpers for Settings → Outbox (no DOM). Nothing here ever returns the text "null".

export const PAGE_SIZE = 50;

/** Text for display: null, undefined and the strings "null"/"undefined" become the fallback. */
export function text(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  const out = String(value).trim();
  return out === '' || out === 'null' || out === 'undefined' ? fallback : out;
}

/** 'ENGAGEMENT_LETTER' -> 'Engagement letter'. */
export function kindLabel(kind) {
  const raw = text(kind);
  if (!raw) return 'Message';
  const words = raw.replace(/[_-]+/g, ' ').trim().toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Filter options from the kinds seen so far, always led by "All kinds" (value ''). */
export function kindOptions(kinds = []) {
  const seen = [...new Set((Array.isArray(kinds) ? kinds : []).map((k) => text(k)).filter(Boolean))].sort();
  return [{ value: '', label: 'All kinds' }, ...seen.map((value) => ({ value, label: kindLabel(value) }))];
}

/** ['a@x', null, 'b@y'] -> 'a@x, b@y'; '' when there is nobody. */
export function peopleList(list) {
  if (!Array.isArray(list)) return '';
  return list.map((item) => text(item)).filter(Boolean).join(', ');
}

/** Bytes as '812 B', '3.4 KB', '1.2 MB'; '' when unknown. */
export function formatSize(size) {
  const n = Number(size);
  if (size === null || size === undefined || size === '' || !Number.isFinite(n) || n < 0) return '';
  if (n < 1024) return Math.round(n) + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / (1024 * 1024)).toFixed(1) + ' MB';
}

/** Number of pages for a total (at least 1). */
export function pageCount(total, pageSize = PAGE_SIZE) {
  const t = Number(total);
  const s = Number(pageSize);
  if (!Number.isFinite(t) || t <= 0 || !Number.isFinite(s) || s <= 0) return 1;
  return Math.ceil(t / s);
}

/** Clamp a page number into 1..pageCount. */
export function clampPage(page, total, pageSize = PAGE_SIZE) {
  const p = Math.floor(Number(page));
  const max = pageCount(total, pageSize);
  if (!Number.isFinite(p) || p < 1) return 1;
  return Math.min(p, max);
}

/** '1–50 of 120', or 'No messages'. */
export function rangeLabel(page, total, pageSize = PAGE_SIZE) {
  const t = Number(total);
  if (!Number.isFinite(t) || t <= 0) return 'No messages';
  const from = (Math.max(1, page) - 1) * pageSize + 1;
  const to = Math.min(t, Math.max(1, page) * pageSize);
  return from + '–' + to + ' of ' + t;
}

/** Query string for the list call. */
export function listQuery(kind, page) {
  const params = [];
  if (text(kind)) params.push('kind=' + encodeURIComponent(text(kind)));
  params.push('page=' + encodeURIComponent(String(Math.max(1, Math.floor(Number(page)) || 1))));
  return '?' + params.join('&');
}

export function attachmentHref(messageId, index) {
  return '/api/outbox/' + encodeURIComponent(text(messageId)) + '/attachments/' + encodeURIComponent(String(index));
}

/** Attachments as [{label, href}] for a message. */
export function attachmentLinks(message) {
  const items = Array.isArray(message?.attachments) ? message.attachments : [];
  return items.map((item, position) => {
    const index = Number.isInteger(item?.index) ? item.index : position;
    const size = formatSize(item?.size);
    const name = text(item?.filename, 'Attachment ' + (position + 1));
    return { label: size ? name + ' (' + size + ')' : name, filename: name, href: attachmentHref(message?.message_id, index) };
  });
}

/** Safe row fields for the list. */
export function rowOf(message) {
  const attachments = Array.isArray(message?.attachments) ? message.attachments.length : 0;
  return {
    id: text(message?.message_id),
    kind: kindLabel(message?.kind),
    to: peopleList(message?.to) || 'No recipient',
    subject: text(message?.subject, '(no subject)'),
    createdAt: text(message?.created_at),
    attachments,
  };
}
