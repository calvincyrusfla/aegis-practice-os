import test from 'node:test';
import assert from 'node:assert/strict';
import {
  MAX_EML_BYTES,
  attachmentLabel,
  buildSampleEml,
  checkEmlFile,
  emailRows,
  errorText,
  filedMessage,
  formatSize,
  matterLabel,
  pickSampleMatter,
  reasonLabel,
  rfc5322Date,
  sender,
  suggestionMinutes,
} from '../../aegis/web/static/js/time/file-email-model.js';

test('reasonLabel puts each match reason in words', () => {
  assert.equal(reasonLabel('MATTER_NUMBER'), 'Matter number in the subject');
  assert.equal(reasonLabel('ADDRESS'), 'Sender is a contact on this matter');
  assert.equal(reasonLabel('CLIENT_NAME'), 'Client name in the subject');
  assert.equal(reasonLabel('OTHER'), '');
  assert.equal(reasonLabel(null), '');
});

test('checkEmlFile refuses missing, wrong, empty and oversized files before upload', () => {
  assert.equal(checkEmlFile(null), 'Choose an .eml file.');
  assert.match(checkEmlFile({ name: 'notes.pdf', size: 10 }), /\.eml/);
  assert.equal(checkEmlFile({ name: 'mail.eml', size: 0 }), 'The file is empty.');
  assert.match(checkEmlFile({ name: 'mail.eml', size: MAX_EML_BYTES + 1 }), /limit is 10 MB/);
  assert.equal(checkEmlFile({ name: 'mail.EML', size: MAX_EML_BYTES }), '');
  assert.equal(checkEmlFile({ name: 'mail.eml', size: 2048 }), '');
});

test('formatSize and attachmentLabel', () => {
  assert.equal(formatSize(512), '512 bytes');
  assert.equal(formatSize(20480), '20 KB');
  assert.equal(formatSize(3 * 1024 * 1024), '3.0 MB');
  assert.equal(formatSize(undefined), '');
  assert.equal(attachmentLabel({ name: 'records.pdf', size: 20480 }), 'records.pdf (20 KB)');
  assert.equal(attachmentLabel({ name: null }), 'Unnamed attachment');
});

test('suggestionMinutes is 6 per started 250 words, 6 to 30', () => {
  assert.equal(suggestionMinutes(0), 6);
  assert.equal(suggestionMinutes(240), 6);
  assert.equal(suggestionMinutes(251), 12);
  assert.equal(suggestionMinutes(1000), 24);
  assert.equal(suggestionMinutes(5000), 30);
  assert.equal(suggestionMinutes(undefined), 6);
  assert.equal(filedMessage(12), 'Filed. A time suggestion of 12 minutes was added to Time review.');
});

test('emailRows shows the sent time in the firm zone and never null text', () => {
  const email = {
    subject: 'Medical records for 2025-0042',
    from: 'm.dunleavy@example.com',
    from_name: 'Marguerite Dunleavy',
    to: ['e.vance@example.com'],
    cc: [],
    sent_at: '2026-11-16T09:30:00Z',
    word_count: 240,
    attachments: [{ name: 'records.pdf', size: 20480, content_type: 'application/pdf' }],
  };
  const rows = emailRows(email, 'America/Los_Angeles');
  const byLabel = Object.fromEntries(rows.map((r) => [r.label, r.value]));
  assert.equal(byLabel.From, 'Marguerite Dunleavy <m.dunleavy@example.com>');
  assert.equal(byLabel.To, 'e.vance@example.com');
  assert.equal(byLabel.Cc, undefined);
  assert.match(byLabel.Sent, /^Mon 16 Nov 2026, 1:30/);
  assert.equal(byLabel.Words, '240');
  assert.equal(byLabel.Attachments, 'records.pdf (20 KB)');
  const empty = emailRows({ subject: null, from_name: null, from: 'a@example.com', attachments: [] }, '');
  for (const r of empty) assert.doesNotMatch(r.value, /null|undefined|None/);
  assert.equal(sender({ from: 'a@example.com', from_name: 'null' }), 'a@example.com');
});

test('matterLabel and pickSampleMatter', () => {
  const match = {
    matter_id: 'm1',
    matter_number: '2025-0042',
    matter_title: 'Dunleavy v. Harbor',
    client_name: 'M D',
  };
  assert.equal(matterLabel(match), '2025-0042 · Dunleavy v. Harbor · M D');
  const result = { matter_number: '2025-0001', title: 'Estate', client_name: null };
  assert.equal(matterLabel(result), '2025-0001 · Estate');
  assert.equal(pickSampleMatter([{ matter_id: 'x' }, match]), match);
  assert.equal(pickSampleMatter([]), null);
  assert.equal(pickSampleMatter(undefined), null);
});

test('rfc5322Date formats in UTC', () => {
  assert.equal(rfc5322Date(new Date('2026-11-16T09:30:05Z')), 'Mon, 16 Nov 2026 09:30:05 +0000');
});

test('buildSampleEml produces RFC 5322 text with CRLF line ends', () => {
  const eml = buildSampleEml({
    matterNumber: '2025-0042',
    clientName: 'Marguerite Dunleavy',
    now: new Date('2026-11-16T09:30:00Z'),
    id: 'abc',
  });
  assert.ok(!/[^\r]\n/.test(eml), 'every LF follows a CR');
  assert.ok(!/\r(?!\n)/.test(eml), 'every CR is followed by LF');
  const [head, bodyText] = eml.split('\r\n\r\n');
  assert.ok(bodyText.length > 0);
  const headers = head.split('\r\n');
  for (const line of headers) assert.match(line, /^[A-Za-z-]+: \S/);
  const names = headers.map((l) => l.split(':')[0]);
  for (const name of ['From', 'To', 'Subject', 'Date', 'Message-ID', 'MIME-Version', 'Content-Type']) {
    assert.ok(names.includes(name), name);
  }
  assert.ok(headers.includes('Subject: Signed authorisations for [2025-0042]'));
  assert.ok(headers.includes('Date: Mon, 16 Nov 2026 09:30:00 +0000'));
  assert.ok(headers.includes('Message-ID: <sample-abc@example.com>'));
  assert.match(headers.find((l) => l.startsWith('From:')), /@example\.com>$/);
  for (const line of eml.split('\r\n')) assert.ok(line.length <= 78, line);
  assert.ok(/^[\x00-\x7f]*$/.test(eml), 'ASCII only');
  const odd = buildSampleEml({ matterNumber: '2025-0001\r\nBcc: x@example.com', now: new Date(0) });
  assert.ok(!odd.includes('\r\nBcc:'), 'no header injection');
});

test('errorText shows the API message', () => {
  assert.equal(errorText({ code: 'EMAIL_ALREADY_FILED', message: 'This email is already filed.' }),
    'This email is already filed.');
  assert.equal(errorText({ code: 'EMAIL_ALREADY_FILED' }), 'This email is already filed to that matter.');
  assert.equal(errorText({ code: 'X', message: 'Boom' }), 'Boom');
  assert.equal(errorText(null), 'Something went wrong. Try again.');
});
