// Pure helpers for filing an email to a matter (docs/api-filing-settlements.md, docs/portal-rules.md
// Rules 12-15). No DOM here, so node --test can cover it.

import { instantLabel, text } from '../calendar/calendar-model.js';

export { text };

/** The upload limit of POST /api/email-filing/preview and POST /api/email-filing. */
export const MAX_EML_BYTES = 10 * 1024 * 1024;

const REASON_LABELS = {
  MATTER_NUMBER: 'Matter number in the subject',
  ADDRESS: 'Sender is a contact on this matter',
  CLIENT_NAME: 'Client name in the subject',
};

/** A match reason in words; '' for an unknown reason. */
export function reasonLabel(reason) {
  return REASON_LABELS[text(reason)] ?? '';
}

/** 20480 -> '20 KB'; 3145728 -> '3.0 MB'; 512 -> '512 bytes'. */
export function formatSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '';
  if (n < 1024) return Math.round(n) + (Math.round(n) === 1 ? ' byte' : ' bytes');
  if (n < 1024 * 1024) return Math.round(n / 1024) + ' KB';
  return (n / (1024 * 1024)).toFixed(1) + ' MB';
}

/** Why a chosen file cannot be uploaded, or '' when it can. Checked before any upload. */
export function checkEmlFile(file) {
  if (!file) return 'Choose an .eml file.';
  const name = text(file.name);
  if (!/\.eml$/i.test(name)) return 'Choose an email saved as an .eml file.';
  const size = Number(file.size);
  if (!Number.isFinite(size) || size <= 0) return 'The file is empty.';
  if (size > MAX_EML_BYTES) return 'The file is ' + formatSize(size) + '. The limit is 10 MB.';
  return '';
}

/** Minutes of the Time Review suggestion: 6 per started 250 words, at least 6 and at most 30. */
export function suggestionMinutes(wordCount) {
  const words = Number(wordCount);
  const started = Number.isFinite(words) && words > 0 ? Math.ceil(words / 250) : 1;
  return Math.min(30, Math.max(6, started * 6));
}

/** The message shown after filing. */
export function filedMessage(minutes) {
  const n = Number.isInteger(minutes) ? minutes : suggestionMinutes(0);
  const unit = n === 1 ? ' minute' : ' minutes';
  return 'Filed. A time suggestion of ' + n + unit + ' was added to Time review.';
}

/** 'Marguerite Dunleavy <m.dunleavy@example.com>', or just the address. */
export function sender(email) {
  const name = text(email?.from_name);
  const address = text(email?.from);
  if (name && address) return name + ' <' + address + '>';
  return name || address;
}

function list(values) {
  return (Array.isArray(values) ? values : []).map((v) => text(v)).filter(Boolean).join(', ');
}

/** One attachment in words: 'records.pdf (20 KB)'. */
export function attachmentLabel(attachment) {
  const name = text(attachment?.name, 'Unnamed attachment');
  const size = formatSize(attachment?.size);
  return size ? name + ' (' + size + ')' : name;
}

/** The preview's email as [{label, value}] rows; empty values are left out. Sent at is in the firm zone. */
export function emailRows(email, timeZone) {
  const attachments = Array.isArray(email?.attachments) ? email.attachments : [];
  const words = Number(email?.word_count);
  const rows = [
    { label: 'Subject', value: text(email?.subject, '(no subject)') },
    { label: 'From', value: sender(email) },
    { label: 'To', value: list(email?.to) },
    { label: 'Cc', value: list(email?.cc) },
    { label: 'Sent', value: text(email?.sent_at) ? instantLabel(email.sent_at, timeZone) : '' },
    { label: 'Words', value: Number.isFinite(words) ? String(words) : '' },
    {
      label: 'Attachments',
      value: attachments.length ? attachments.map(attachmentLabel).join(', ') : 'No attachments',
    },
  ];
  return rows.filter((r) => r.value);
}

/** '2025-0042 · Dunleavy v. Harbor Freight · Marguerite Dunleavy' from a match or a search result. */
export function matterLabel(matter) {
  const title = text(matter?.matter_title) || text(matter?.title);
  return [text(matter?.matter_number), title, text(matter?.client_name)].filter(Boolean).join(' · ');
}

/** The first matter that has a matter number, for the demo sample email; null when there is none. */
export function pickSampleMatter(matters) {
  const all = Array.isArray(matters) ? matters : [];
  return all.find((m) => text(m?.matter_number) && text(m?.matter_id)) ?? null;
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const pad2 = (n) => String(n).padStart(2, '0');

/** RFC 5322 date in UTC: 'Mon, 16 Nov 2026 09:30:00 +0000'. */
export function rfc5322Date(date) {
  const d = date instanceof Date ? date : new Date(date);
  const time = [pad2(d.getUTCHours()), pad2(d.getUTCMinutes()), pad2(d.getUTCSeconds())].join(':');
  return (
    DAYS[d.getUTCDay()] + ', ' + pad2(d.getUTCDate()) + ' ' + MONTHS[d.getUTCMonth()] + ' ' +
    d.getUTCFullYear() + ' ' + time + ' +0000'
  );
}

function ascii(value, fallback) {
  // Header text must stay plain ASCII without line breaks.
  const out = text(value).replace(/[\r\n]+/g, ' ').replace(/[^\x20-\x7e]/g, '');
  return out.trim() || fallback;
}

/**
 * A fictional email as RFC 5322 text with CRLF line ends, for the demo "Use a sample email" helper.
 * The subject carries the matter number in brackets so the preview suggests that matter.
 */
export function buildSampleEml({ matterNumber, clientName, now = new Date(), id = '' } = {}) {
  const number = ascii(matterNumber, '2025-0001');
  const when = now instanceof Date ? now : new Date(now);
  const token = ascii(id, String(when.getTime())).replace(/[^A-Za-z0-9.-]/g, '');
  const client = ascii(clientName, 'the client');
  const lines = [
    'From: Priya Okafor <p.okafor@example.com>',
    'To: Eleanor Vance <e.vance@example.com>',
    'Subject: Signed authorisations for [' + number + ']',
    'Date: ' + rfc5322Date(when),
    'Message-ID: <sample-' + token + '@example.com>',
    'MIME-Version: 1.0',
    'Content-Type: text/plain; charset=us-ascii',
    'Content-Transfer-Encoding: 7bit',
    '',
    'Hello Eleanor,',
    '',
    'Attached are the signed records authorisations for matter ' + number + '.',
    'Please let me know if anything else needs to be signed before the',
    'records requests go out this week. Client: ' + client.slice(0, 50),
    '',
    'This is a sample email made by the Aegis demo edition. All names are',
    'fictional.',
    '',
    'Kind regards,',
    'Priya Okafor',
    '',
  ];
  return lines.join('\r\n');
}

/** The text of an error for the user: the API message when there is one. */
export function errorText(error) {
  if (error && error.code === 'EMAIL_ALREADY_FILED') {
    return text(error.message, 'This email is already filed to that matter.');
  }
  return text(error?.message, 'Something went wrong. Try again.');
}
