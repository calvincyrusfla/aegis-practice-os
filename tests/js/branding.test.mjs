import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  composeTitle,
  replaceProductName,
  showPoweredBy,
  supportBannerText,
  titleName,
} from '../../aegis/web/static/js/branding.js';

test('composeTitle joins the page title and the name once', () => {
  assert.equal(composeTitle('Sign document', 'Hart Law'), 'Sign document · Hart Law');
  assert.equal(composeTitle('Sign document · Hart Law', 'Hart Law'), 'Sign document · Hart Law');
  assert.equal(composeTitle('Sign document', ''), 'Sign document');
  assert.equal(composeTitle(null, 'Hart Law'), 'Hart Law');
});

test('composeTitle puts the app name in place of the product name', () => {
  const name = 'Hale & Whitcombe Practice';
  assert.equal(composeTitle('Dashboard · Aegis', name), 'Dashboard · Hale & Whitcombe Practice');
  assert.equal(composeTitle('Aegis', name), name);
  assert.equal(composeTitle('Aegis Practice OS', name), name);
  assert.equal(composeTitle('Trust · Aegis Practice OS', name), 'Trust · Hale & Whitcombe Practice');
  assert.doesNotMatch(composeTitle('Billing · Aegis', name), /Aegis/);
  // Running again on the branded title leaves it as it is.
  const once = composeTitle('Dashboard · Aegis', name);
  assert.equal(composeTitle(once, name), once);
});

test('composeTitle keeps Aegis when the app name is Aegis', () => {
  assert.equal(composeTitle('Dashboard · Aegis', 'Aegis'), 'Dashboard · Aegis');
  assert.equal(composeTitle('Aegis', 'Aegis'), 'Aegis');
  assert.equal(composeTitle('Dashboard · Aegis', 'Aegis Practice OS'), 'Dashboard · Aegis Practice OS');
});

test('titleName uses portal_name on the portal', () => {
  const b = { app_name: 'Hart Law', portal_name: 'Hart Law Client Portal' };
  assert.equal(titleName(b, true), 'Hart Law Client Portal');
  assert.equal(titleName(b, false), 'Hart Law');
  assert.equal(titleName(null, false), '');
});

test('replaceProductName only replaces a whole product label', () => {
  assert.equal(replaceProductName('AEGIS', 'Hart Law'), 'Hart Law');
  assert.equal(replaceProductName('Aegis Practice OS', 'Hart Law'), 'Hart Law');
  assert.equal(replaceProductName('Aegis mobile', 'Hart'), 'Hart mobile');
  assert.equal(replaceProductName('Aegis Holdings LLC', 'Hart Law'), 'Aegis Holdings LLC');
  assert.equal(replaceProductName('Aegis', ''), 'Aegis');
});

test('showPoweredBy is true only when show_powered_by is true', () => {
  assert.equal(showPoweredBy({ show_powered_by: true }), true);
  assert.equal(showPoweredBy({ show_powered_by: false }), false);
  assert.equal(showPoweredBy({}), false);
  assert.equal(showPoweredBy(null), false);
});

test('supportBannerText names the technician and never shows empty values', () => {
  const session = { technician_name: 'Sam Ortiz', expires_at: '2026-11-17T15:30:00Z' };
  const text = supportBannerText(session, 'en-US');
  assert.match(text, /^Support session: Sam Ortiz can view \(not change\) data until .+\.$/);
  assert.doesNotMatch(text, /null|undefined|None/);
  assert.equal(
    supportBannerText({ technician_name: 'Sam Ortiz' }),
    'Support session: Sam Ortiz can view (not change) data.',
  );
  assert.equal(supportBannerText(null), '');
});
