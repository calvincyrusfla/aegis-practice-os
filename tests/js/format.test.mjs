import { test } from 'node:test';
import assert from 'node:assert/strict';

import { formatDate, formatHours, formatMoney, initials } from '../../aegis/web/static/js/format.js';

test('formatMoney formats the decimal string with a dollar sign, commas and cents', () => {
  assert.equal(formatMoney('1234.5'), '$1,234.50');
  assert.equal(formatMoney('0'), '$0.00');
  assert.equal(formatMoney('12'), '$12.00');
  assert.equal(formatMoney('1234567.89'), '$1,234,567.89');
  assert.equal(formatMoney('999.99'), '$999.99');
  assert.equal(formatMoney('-1234.5'), '-$1,234.50');
  assert.equal(formatMoney('.5'), '$0.50');
});

test('formatMoney never goes through floating point', () => {
  assert.equal(formatMoney('0.1'), '$0.10');
  assert.equal(formatMoney('90071992547409931.23'), '$90,071,992,547,409,931.23');
  assert.equal(formatMoney('1.005'), '$1.01');
  assert.equal(formatMoney('1.004'), '$1.00');
  assert.equal(formatMoney('-0.001'), '$0.00');
});

test('formatMoney rejects values that are not decimal strings', () => {
  assert.throws(() => formatMoney('abc'), TypeError);
  assert.throws(() => formatMoney(''), TypeError);
  assert.throws(() => formatMoney('1,234'), TypeError);
});

test('formatHours shows whole minutes as hours with two decimals', () => {
  assert.equal(formatHours(90), '1.50');
  assert.equal(formatHours(0), '0.00');
  assert.equal(formatHours(6), '0.10');
  assert.equal(formatHours(60), '1.00');
  assert.equal(formatHours(100), '1.67');
  assert.equal(formatHours(1), '0.02');
  assert.equal(formatHours(-90), '-1.50');
  assert.throws(() => formatHours(1.5), TypeError);
});

test('formatDate supports the weekday and long styles', () => {
  assert.equal(formatDate('2026-11-13', 'weekday'), 'Fri 13 Nov');
  assert.equal(formatDate('2026-11-13', 'long'), '13 Nov 2026');
  assert.equal(formatDate('2026-11-13'), '13 Nov 2026');
  assert.equal(formatDate('2026-01-01T09:30:00-05:00', 'weekday'), 'Thu 1 Jan');
  assert.throws(() => formatDate('2026-02-30'), RangeError);
  assert.throws(() => formatDate('13/11/2026'), TypeError);
  assert.throws(() => formatDate('2026-11-13', 'short'), RangeError);
});

test('initials takes the first letters of the first and last names', () => {
  assert.equal(initials('Eleanor Vance'), 'EV');
  assert.equal(initials('  maya   chen '), 'MC');
  assert.equal(initials('Thomas J. Whitcombe'), 'TW');
  assert.equal(initials('Owen'), 'O');
  assert.equal(initials(''), '');
});
