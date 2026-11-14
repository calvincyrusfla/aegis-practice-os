import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  canMerge,
  dayBar,
  mergeNarrative,
  nextIndex,
  previewBillable,
  suggestedMinutes,
} from '../../aegis/web/static/js/time/review-model.js';

test('suggestedMinutes returns measured minutes or null', () => {
  assert.equal(suggestedMinutes({ measured_minutes: 4 }), 4);
  assert.equal(suggestedMinutes({ measured_minutes: 0 }), 0);
  assert.equal(suggestedMinutes({ measured_minutes: null }), null);
  assert.equal(suggestedMinutes({}), null);
  assert.equal(suggestedMinutes(null), null);
});

test('previewBillable rounds up to the increment', () => {
  assert.equal(previewBillable(4), 6);
  assert.equal(previewBillable(6), 6);
  assert.equal(previewBillable(7), 12);
  assert.equal(previewBillable(0), 0);
  assert.equal(previewBillable(10, 15), 15);
  assert.equal(previewBillable(10, 1), 10);
  assert.equal(previewBillable(null), 0);
});

test('dayBar totals the tiles with integer percent', () => {
  const bar = dayBar({
    released_minutes: 200,
    target_minutes: 480,
    suggestions: [
      { status: 'OPEN', measured_minutes: 10 },
      { status: 'OPEN', measured_minutes: null },
      { status: 'DISMISSED', measured_minutes: 99 },
    ],
    drafts: [{ flag_count: 2 }, { flag_count: 0 }, { flag_count: 1 }],
  });
  assert.deepEqual(bar, {
    releasedMinutes: 200,
    targetMinutes: 480,
    suggestedMinutes: 10,
    suggestedCount: 2,
    flagCount: 3,
    meterPct: 41,
  });
});

test('dayBar caps the meter and copes with no target or empty data', () => {
  assert.equal(dayBar({ released_minutes: 600, target_minutes: 480 }).meterPct, 100);
  assert.equal(dayBar({ released_minutes: 60, target_minutes: 0 }).meterPct, 0);
  const empty = dayBar({});
  assert.equal(empty.flagCount, 0);
  assert.equal(empty.suggestedCount, 0);
});

test('nextIndex clamps and handles empty lists', () => {
  assert.equal(nextIndex(0, 1, 3), 1);
  assert.equal(nextIndex(2, 1, 3), 2);
  assert.equal(nextIndex(0, -1, 3), 0);
  assert.equal(nextIndex(-1, 1, 3), 0);
  assert.equal(nextIndex(-1, -1, 3), 2);
  assert.equal(nextIndex(0, 1, 0), -1);
});

test('canMerge needs two or more OPEN suggestions', () => {
  const open = { status: 'OPEN' };
  assert.equal(canMerge([]), false);
  assert.equal(canMerge([open]), false);
  assert.equal(canMerge([open, open]), true);
  assert.equal(canMerge([open, { status: 'ACCEPTED' }]), false);
  assert.equal(canMerge(null), false);
});

test('mergeNarrative returns only the first narrative, never a joined one', () => {
  assert.equal(
    mergeNarrative([{ suggested_narrative: 'Reviewed lease' }, { suggested_narrative: 'Called client' }]),
    'Reviewed lease',
  );
  assert.equal(mergeNarrative([{ suggested_narrative: '', title: 'Call' }]), 'Call');
  assert.equal(mergeNarrative([]), '');
});
