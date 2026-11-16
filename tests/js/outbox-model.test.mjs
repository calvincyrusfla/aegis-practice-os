import test from 'node:test';
import assert from 'node:assert/strict';
import {
  attachmentHref,
  attachmentLinks,
  clampPage,
  formatSize,
  kindLabel,
  kindOptions,
  listQuery,
  pageCount,
  peopleList,
  rangeLabel,
  rowOf,
  text,
} from '../../aegis/web/static/js/settings/outbox-model.js';

test('text never yields null', () => {
  assert.equal(text(null), '');
  assert.equal(text('null', 'x'), 'x');
  assert.equal(text(undefined, 'x'), 'x');
  assert.equal(text(' hi '), 'hi');
});

test('kind labels and options', () => {
  assert.equal(kindLabel('ENGAGEMENT_LETTER'), 'Engagement letter');
  assert.equal(kindLabel(null), 'Message');
  const options = kindOptions(['B', 'A', 'A', null]);
  assert.deepEqual(options.map((o) => o.value), ['', 'A', 'B']);
  assert.equal(options[0].label, 'All kinds');
});

test('people, sizes and paging', () => {
  assert.equal(peopleList(['a@x.com', null, 'b@y.com']), 'a@x.com, b@y.com');
  assert.equal(peopleList(null), '');
  assert.equal(formatSize(812), '812 B');
  assert.equal(formatSize(3482), '3.4 KB');
  assert.equal(formatSize(null), '');
  assert.equal(pageCount(0), 1);
  assert.equal(pageCount(50), 1);
  assert.equal(pageCount(51), 2);
  assert.equal(pageCount(100, 25), 4);
  assert.equal(clampPage(9, 120), 3);
  assert.equal(clampPage('x', 120), 1);
  assert.equal(rangeLabel(2, 120), '51–100 of 120');
  assert.equal(rangeLabel(1, 0), 'No messages');
});

test('queries, links and rows', () => {
  assert.equal(listQuery('', 1), '?page=1');
  assert.equal(listQuery('A B', 2), '?kind=A%20B&page=2');
  assert.equal(attachmentHref('id1', 0), '/api/outbox/id1/attachments/0');
  const links = attachmentLinks({ message_id: 'm', attachments: [{ index: 1, filename: null, size: 2048 }] });
  assert.equal(links[0].href, '/api/outbox/m/attachments/1');
  assert.equal(links[0].label, 'Attachment 1 (2.0 KB)');
  const row = rowOf({ message_id: 'm', kind: 'X', to: [], subject: null, created_at: null, attachments: [] });
  assert.equal(row.to, 'No recipient');
  assert.equal(row.subject, '(no subject)');
  assert.equal(row.createdAt, '');
  assert.equal(row.attachments, 0);
});
