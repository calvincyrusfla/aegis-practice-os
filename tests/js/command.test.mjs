import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  HELP_TEXT,
  cancelCommand,
  parseAmount,
  parseCommand,
  previewLine,
  runCommand,
} from '../../aegis/web/static/js/command.js';

test('parseCommand reads hours and turns them into whole minutes', () => {
  assert.deepEqual(parseCommand('t 0.3 mercer draft motion to compel'), {
    kind: 'time',
    minutes: 18,
    hours: '0.3',
    matterQuery: 'mercer',
    narrative: 'draft motion to compel',
  });
  assert.equal(parseCommand('t 0.1 linden call').minutes, 6);
  const longForm = parseCommand('time 1.25 keller review production');
  assert.equal(longForm.minutes, 75);
  assert.equal(longForm.matterQuery, 'keller');
  assert.equal(longForm.narrative, 'review production');
  assert.equal(parseCommand('t 2 keller trial prep').minutes, 120);
  assert.equal(parseCommand('t .5 keller memo').minutes, 30);
});

test('parseCommand converts hours without floating-point drift', () => {
  // 0.7 * 60 is 41.99999… in floating point; the parser must give 42.
  assert.equal(parseAmount('0.7').minutes, 42);
  assert.equal(parseAmount('0.3').minutes, 18);
  assert.equal(parseAmount('1.1').minutes, 66);
  assert.equal(parseAmount('2.35').minutes, 141);
});

test('parseCommand reads minutes with the m suffix', () => {
  assert.deepEqual(parseCommand('t 18m linden call with client'), {
    kind: 'time',
    minutes: 18,
    hours: null,
    matterQuery: 'linden',
    narrative: 'call with client',
  });
  assert.equal(parseCommand('T 45min keller').minutes, 45);
  assert.equal(parseCommand('t 45min keller').narrative, '');
});

test('parseCommand understands go commands', () => {
  assert.deepEqual(parseCommand('go time'), { kind: 'go', route: 'time' });
  assert.deepEqual(parseCommand('go review'), { kind: 'go', route: 'review' });
  assert.deepEqual(parseCommand('go my day'), { kind: 'go', route: 'my-day' });
  assert.deepEqual(parseCommand('  Go   Billing '), { kind: 'go', route: 'billing' });
});

test('parseCommand answers help for anything else', () => {
  for (const text of ['', 'hello', 't', 't 0.3', 't abc mercer', 't 0 mercer', 't -1 mercer', 't 1.2.3 x', 'go nowhere']) {
    assert.deepEqual(parseCommand(text), { kind: 'help' }, text);
  }
});

test('previewLine names the minutes, matter and narrative', () => {
  const line = previewLine(parseCommand('t 0.3 linden draft motion to compel'), {
    matter_number: '2025-0001-001',
    title: 'Linden Row Properties v. Harbor',
  });
  assert.equal(
    line,
    'Draft 18 min on 2025-0001-001 Linden Row Properties v. Harbor : "draft motion to compel" — Enter to save, Esc to cancel',
  );
});

function fakeCtx(matters) {
  const calls = { get: [], post: [], navigate: [], toast: [], preview: [] };
  return {
    calls,
    today: '2026-11-14',
    api: {
      get: async (path) => {
        calls.get.push(path);
        return { matters };
      },
      post: async (path, body) => {
        calls.post.push([path, body]);
        return { entry_id: 'e1', matter_number: matters[0].matter_number };
      },
    },
    navigate: (hash) => calls.navigate.push(hash),
    toast: (...args) => calls.toast.push(args),
    showPreview: (text, kind) => calls.preview.push([text, kind]),
  };
}

test('runCommand previews a time command first and saves it on the second Enter', async () => {
  const ctx = fakeCtx([{ matter_id: 'm1', matter_number: '2025-0001-001', title: 'Linden Row' }]);
  cancelCommand(ctx);
  const first = await runCommand('t 18m linden call', ctx);
  assert.deepEqual(first, { kind: 'time', saved: false });
  assert.equal(ctx.calls.post.length, 0);
  assert.match(ctx.calls.get[0], /^\/api\/time\/matters\?q=linden&limit=20$/);
  assert.equal(ctx.calls.preview.at(-1)[1], 'preview');

  const second = await runCommand('t 18m linden call', ctx);
  assert.equal(second.saved, true);
  assert.deepEqual(ctx.calls.post[0], [
    '/api/time/entries',
    { matter_id: 'm1', entry_date: '2026-11-14', actual_minutes: 18, narrative: 'call' },
  ]);
  assert.equal(ctx.calls.toast[0][1], 'success');
  ctx.calls.toast[0][2].onClick();
  assert.deepEqual(ctx.calls.navigate, ['#/time']);
});

test('runCommand navigates for go and shows help for unknown input', async () => {
  const ctx = fakeCtx([]);
  assert.deepEqual(await runCommand('go my day', ctx), { kind: 'go', route: 'my-day' });
  assert.deepEqual(ctx.calls.navigate, ['#/my-day']);
  assert.deepEqual(await runCommand('what', ctx), { kind: 'help' });
  assert.deepEqual(ctx.calls.preview.at(-1), [HELP_TEXT, 'help']);
});

test('runCommand reports when no matter matches', async () => {
  const ctx = fakeCtx([]);
  cancelCommand(ctx);
  await runCommand('t 0.2 nobody call', ctx);
  assert.equal(ctx.calls.preview.at(-1)[1], 'error');
  assert.equal(ctx.calls.post.length, 0);
});
