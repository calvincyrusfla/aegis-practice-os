// Technician panel (/tech/). Talks only to /api/technician; pure logic lives in tech-model.js.

import { confirmDialog, h, toast } from '../ui.js';
import {
  DEFAULT_ACCENT,
  DEFAULT_MINUTES,
  DEFAULT_PRIMARY,
  MIN_REASON_LENGTH,
  TABS,
  US_TIMEZONES,
  activityKindLabel,
  activityRows,
  brandingPayload,
  bytesLabel,
  checkPair,
  dateTimeText,
  errorMessage,
  expiresInLabel,
  lengthOptions,
  minutesLabel,
  normalizeHex,
  parseRoute,
  previewColors,
  sessionStatusLabel,
  text,
  textFromLines,
  validateSupportRequest,
} from './tech-model.js';

const $ = (id) => document.getElementById(id);
const API = '/api/technician';

const state = {
  me: null,
  renderToken: 0,
};

// ---- API ----

class ApiError extends Error {
  constructor(message, status, code, body) {
    super(message);
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

async function request(path, options = {}) {
  const res = await fetch(path, { credentials: 'same-origin', ...options });
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) throw new ApiError(errorMessage(body), res.status, text(body?.code), body);
  return body;
}

function jsonOptions(method, payload) {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  };
}

const api = {
  get: (path) => request(API + path),
  post: (path, payload) => request(API + path, jsonOptions('POST', payload ?? {})),
  put: (path, payload) => request(API + path, jsonOptions('PUT', payload ?? {})),
  del: (path) => request(API + path, { method: 'DELETE' }),
  upload: (path, file) => {
    const form = new FormData();
    form.append('file', file);
    return request(API + path, { method: 'POST', body: form });
  },
};

/** Show the sign-in form when the session has ended; returns true when handled. */
function handleAuthError(err) {
  if (err instanceof ApiError && err.status === 401) {
    setMe(null);
    renderSignIn('Your session has ended. Sign in again.');
    return true;
  }
  return false;
}

// ---- Page helpers ----

function main() {
  return $('tech-main');
}

function show(...nodes) {
  main().replaceChildren(...nodes.filter((node) => node instanceof Node));
}

function showLoading() {
  show(h('p', { class: 'muted', role: 'status' }, 'Loading…'));
}

function errorBox(message) {
  return h('p', { class: 'notice notice--error', role: 'alert' }, message);
}

function setTitle(part) {
  document.title = [part, 'Technician panel'].filter(Boolean).join(' · ');
}

function focusHeading() {
  const heading = main().querySelector('h1');
  if (heading) {
    heading.setAttribute('tabindex', '-1');
    heading.focus({ preventScroll: false });
  }
}

let fieldCount = 0;

/** A labelled field; control is an input, select or textarea without an id. */
function field(label, control, hint = '') {
  fieldCount += 1;
  const id = 'f-' + fieldCount;
  control.id = id;
  const hintNode = hint ? h('p', { class: 'field__hint', id: id + '-hint' }, hint) : null;
  if (hintNode) control.setAttribute('aria-describedby', hintNode.id);
  return h('div', { class: 'field' }, h('label', { for: id }, label), control, hintNode);
}

function textInput(name, value, attrs = {}) {
  return h('input', { type: 'text', name, value: text(value), class: 'input', ...attrs });
}

function table(caption, headers, rows) {
  return h(
    'table',
    { class: 'table' },
    h('caption', { class: 'visually-hidden' }, caption),
    h('thead', {}, h('tr', {}, ...headers.map((label) => h('th', { scope: 'col' }, label)))),
    h('tbody', {}, ...rows.map((cells) => h('tr', {}, ...cells.map((cell) => h('td', {}, cell))))),
  );
}

function definitionList(pairs) {
  const items = [];
  for (const [term, value] of pairs) {
    items.push(h('dt', {}, term), h('dd', {}, text(value, '—')));
  }
  return h('dl', { class: 'facts' }, ...items);
}

// ---- Header and tabs ----

function setMe(me) {
  state.me = me;
  const header = $('tech-header');
  if (!me) {
    header.hidden = true;
    return;
  }
  $('header-user').textContent = text(me.display_name, text(me.username));
  header.hidden = false;
  updateTabs(parseRoute(location.hash));
}

function updateTabs(route) {
  $('tabs').replaceChildren(
    ...TABS.map((tab) =>
      h(
        'a',
        {
          class: 'tab' + (tab.key === route.name ? ' tab--active' : ''),
          href: tab.href,
          'aria-current': tab.key === route.name ? 'page' : null,
        },
        tab.label,
      ),
    ),
  );
}

// ---- Sign-in ----

function renderSignIn(notice = '') {
  setTitle('Sign in');
  const error = h('div', { 'aria-live': 'assertive' });
  if (notice) error.replaceChildren(h('p', { class: 'notice' }, notice));
  const username = textInput('username', '', { autocomplete: 'username', required: true });
  const passphrase = h('input', {
    type: 'password',
    name: 'passphrase',
    class: 'input',
    autocomplete: 'current-password',
    required: true,
  });
  const code = h('input', {
    type: 'text',
    name: 'code',
    class: 'input input--code',
    inputmode: 'numeric',
    autocomplete: 'one-time-code',
    pattern: '[0-9]{6}',
    maxlength: '6',
    required: true,
  });
  const submit = h('button', { type: 'submit', class: 'button button--primary' }, 'Sign in');
  const form = h(
    'form',
    { class: 'card sign-in', novalidate: true, 'aria-labelledby': 'sign-in-title' },
    h('h1', { id: 'sign-in-title' }, 'Technician sign-in'),
    h('p', { class: 'muted' }, 'For the implementer of this installation only.'),
    error,
    field('Username', username),
    field('Passphrase', passphrase),
    field('Authenticator code', code, 'The 6-digit code from your authenticator app.'),
    h('div', { class: 'actions' }, submit),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const values = {
      username: username.value.trim(),
      passphrase: passphrase.value,
      code: code.value.replace(/\s+/g, ''),
    };
    if (!values.username || !values.passphrase || !/^[0-9]{6}$/.test(values.code)) {
      const message = 'Enter your username, passphrase and the 6-digit code.';
      error.replaceChildren(errorBox(message));
      return;
    }
    submit.disabled = true;
    try {
      const me = await api.post('/sign-in', values);
      passphrase.value = '';
      setMe(me);
      if (!location.hash) history.replaceState(null, '', '#/branding');
      renderRoute();
    } catch (err) {
      error.replaceChildren(errorBox(signInError(err)));
      code.value = '';
      code.focus();
    } finally {
      submit.disabled = false;
    }
  });
  show(form);
  username.focus();
}

function signInError(err) {
  if (!(err instanceof ApiError)) return 'The server could not be reached. Try again.';
  if (err.code === 'SIGN_IN_LOCKED') {
    const until = dateTimeText(err.body?.locked_until ?? err.body?.unlock_at);
    const base = text(err.message, 'This account is locked for 15 minutes.');
    return until && !base.includes(until) ? base + ' Unlocks at ' + until + '.' : base;
  }
  return err.message;
}

// ---- Routing ----

async function renderRoute() {
  if (!state.me) return;
  const route = parseRoute(location.hash);
  updateTabs(route);
  state.renderToken += 1;
  const token = state.renderToken;
  showLoading();
  const renderers = {
    branding: renderBranding,
    support: renderSupport,
    firm: renderFirm,
    health: renderHealth,
    activity: renderActivity,
  };
  try {
    await renderers[route.name](token);
  } catch (err) {
    if (handleAuthError(err)) return;
    if (token !== state.renderToken) return;
    show(h('h1', {}, 'Something went wrong'), errorBox(err.message));
    return;
  }
  if (token === state.renderToken) focusHeading();
}

// ---- Branding ----

function colorField(label, name, value) {
  const hex = normalizeHex(value) || (name === 'primary_color' ? DEFAULT_PRIMARY : DEFAULT_ACCENT);
  const picker = h('input', { type: 'color', class: 'color-picker', value: hex.toLowerCase() });
  const input = textInput(name, hex, {
    class: 'input input--hex',
    maxlength: '7',
    spellcheck: 'false',
  });
  picker.setAttribute('aria-label', label + ' picker');
  picker.addEventListener('input', () => {
    input.value = picker.value.toUpperCase();
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  input.addEventListener('input', () => {
    const ok = normalizeHex(input.value);
    if (ok) picker.value = ok.toLowerCase();
    input.setAttribute('aria-invalid', ok ? 'false' : 'true');
  });
  fieldCount += 1;
  const id = 'f-' + fieldCount;
  input.id = id;
  return {
    input,
    node: h(
      'div',
      { class: 'field' },
      h('label', { for: id }, label + ' (#RRGGBB)'),
      h('div', { class: 'color-row' }, picker, input),
    ),
  };
}

function imageField(label, kind, branding, onChange) {
  const has = kind === 'logo' ? branding?.has_logo : branding?.has_icon;
  const version = encodeURIComponent(text(branding?.version, '0'));
  const src = '/branding/' + kind + '?v=' + version;
  const preview = has
    ? h('img', { class: 'image-field__preview', src, alt: label })
    :h('p', { class: 'muted' }, 'None uploaded. The Aegis ' + kind + ' is used.');
  const accept = kind === 'logo' ? 'image/png,image/svg+xml' : 'image/png,image/x-icon,.ico';
  const file = h('input', { type: 'file', accept, class: 'input-file' });
  const hint = kind === 'logo' ? 'PNG or SVG, at most 512 KB.' : 'PNG 256 × 256 or ICO.';
  file.addEventListener('change', async () => {
    const chosen = file.files?.[0];
    if (!chosen) return;
    file.disabled = true;
    try {
      await api.upload('/branding/' + kind, chosen);
      toast(label + ' uploaded.', 'success');
      onChange();
    } catch (err) {
      if (handleAuthError(err)) return;
      toast(err.message, 'error');
      file.value = '';
    } finally {
      file.disabled = false;
    }
  });
  const remove = has
    ? h('button', { type: 'button', class: 'button' }, 'Remove ' + kind)
    : null;
  remove?.addEventListener('click', async () => {
    const { confirmed } = await confirmDialog({
      title: 'Remove the ' + kind + '?',
      body: 'The Aegis ' + kind + ' is shown again until you upload a new one.',
      confirmLabel: 'Remove',
    });
    if (!confirmed) return;
    try {
      await api.del('/branding/' + kind);
      toast(label + ' removed.', 'success');
      onChange();
    } catch (err) {
      if (handleAuthError(err)) return;
      toast(err.message, 'error');
    }
  });
  return h(
    'fieldset',
    { class: 'image-field' },
    h('legend', {}, label),
    preview,
    field('Upload a new ' + kind, file, hint),
    remove,
  );
}

function previewCard(form, branding) {
  const card = h('section', { class: 'card preview', 'aria-labelledby': 'preview-title' });
  const warnings = h('div', { class: 'preview__warnings', 'aria-live': 'polite' });
  const update = () => {
    const values = Object.fromEntries(new FormData(form).entries());
    const colors = previewColors(values.primary_color, values.accent_color);
    const appName = text(values.app_name, 'Aegis Practice OS');
    const logo = branding?.has_logo
      ? h('img', {
          class: 'preview__logo',
          src: '/branding/logo?v=' + encodeURIComponent(text(branding?.version, '0')),
          alt: '',
        })
      : h('span', { class: 'preview__logo preview__logo--empty', 'aria-hidden': 'true' }, 'A');
    const bar = h(
      'div',
      { class: 'preview__bar', style: `background:${colors.bar};color:${colors.barInk}` },
      logo,
      h('span', {}, appName),
    );
    const button = h(
      'span',
      {
        class: 'preview__button',
        style: `background:${colors.primary};color:${colors.primaryInk}`,
      },
      'Save invoice',
    );
    const badge = h(
      'span',
      { class: 'preview__badge', style: `background:${colors.accent};color:${colors.accentInk}` },
      'New',
    );
    const body = h(
      'div',
      { class: 'preview__body' },
      h('p', {}, 'Primary button and accent badge:'),
      h('div', { class: 'preview__row' }, button, badge),
      values.hide_powered_by ? null : h('p', { class: 'preview__powered' }, 'Powered by Aegis'),
    );
    card.querySelector('.preview__frame').replaceChildren(bar, body);
    const list = checkPair(values.primary_color, values.accent_color);
    if (list.length === 0) {
      const ok = 'Both colours pass the 4.5:1 contrast check.';
      warnings.replaceChildren(h('p', { class: 'notice notice--good' }, ok));
    } else {
      const nodes = list.map((w) => h('p', { class: 'notice notice--warn' }, w));
      warnings.replaceChildren(...nodes);
    }
  };
  card.append(
    h('h2', { id: 'preview-title' }, 'Preview'),
    h('div', { class: 'preview__frame' }),
    warnings,
  );
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
  return card;
}

async function renderBranding(token) {
  setTitle('Branding');
  const data = await api.get('/branding');
  if (token !== state.renderToken) return;
  const branding = data?.branding && typeof data.branding === 'object' ? data.branding : data;
  const letterhead = branding?.letterhead ?? {};
  const primary = colorField('Primary colour', 'primary_color', branding?.primary_color);
  const accent = colorField('Accent colour', 'accent_color', branding?.accent_color);
  const hide = h('input', {
    type: 'checkbox',
    name: 'hide_powered_by',
    value: 'on',
    checked: branding?.show_powered_by === false,
  });
  const result = h('div', { 'aria-live': 'polite' });
  const save = h('button', { type: 'submit', class: 'button button--primary' }, 'Save branding');
  const form = h(
    'form',
    { class: 'card form', novalidate: true, 'aria-labelledby': 'branding-names' },
    h('h2', { id: 'branding-names' }, 'Names'),
    field(
      'App name',
      textInput('app_name', branding?.app_name, { maxlength: '40' }),
      '1 to 40 characters.',
    ),
    field(
      'Short name',
      textInput('short_name', branding?.short_name, { maxlength: '16' }),
      'Browser tab, 1 to 16 characters.',
    ),
    field('Portal name', textInput('portal_name', branding?.portal_name, { maxlength: '60' })),
    field('Email sender name', textInput('email_sender_name', branding?.email_sender_name, {
      maxlength: '60',
    })),
    h('h2', {}, 'Letterhead'),
    field('Firm name', textInput('firm_name', letterhead.firm_name, { maxlength: '120' })),
    field(
      'Address lines',
      h(
        'textarea',
        { name: 'address_lines', class: 'input', rows: '3' },
        textFromLines(letterhead.address_lines),
      ),
      'One line per row.',
    ),
    field('Phone', textInput('phone', letterhead.phone, { maxlength: '120', autocomplete: 'off' })),
    field('Email', textInput('email', letterhead.email, { maxlength: '120', type: 'email' })),
    field('Website', textInput('website', letterhead.website, { maxlength: '120' })),
    h('h2', {}, 'Colours'),
    primary.node,
    accent.node,
    h('div', { class: 'field field--check' }, h('label', {}, hide, ' Hide "Powered by Aegis"')),
    result,
    h('div', { class: 'actions' }, save),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form).entries());
    const payload = brandingPayload(values);
    if (!payload.primary_color || !payload.accent_color) {
      result.replaceChildren(errorBox('Enter both colours as #RRGGBB.'));
      return;
    }
    save.disabled = true;
    try {
      const answer = await api.put('/branding', payload);
      const list = Array.isArray(answer?.warnings) ? answer.warnings : [];
      const notes = list.map((w) => h('p', { class: 'notice notice--warn' }, text(w)));
      result.replaceChildren(h('p', { class: 'notice notice--good' }, 'Branding saved.'), ...notes);
      toast('Branding saved.', 'success');
    } catch (err) {
      if (handleAuthError(err)) return;
      result.replaceChildren(errorBox(err.message));
    } finally {
      save.disabled = false;
    }
  });
  const reload = () => renderRoute();
  const images = h(
    'section',
    { class: 'card', 'aria-labelledby': 'images-title' },
    h('h2', { id: 'images-title' }, 'Logo and icon'),
    imageField('Logo', 'logo', branding, reload),
    imageField('Icon', 'icon', branding, reload),
  );
  show(
    h('h1', {}, 'Branding'),
    h('p', { class: 'muted' }, 'Only the technician can change branding.'),
    h('div', { class: 'grid' }, h('div', {}, form, images), previewCard(form, branding)),
  );
}

// ---- Support access ----

function activeSessionCard(session, onChange) {
  const status = text(session.status);
  const facts = [
    ['Status', sessionStatusLabel(status)],
    ['Reason', text(session.reason)],
    ['Length', minutesLabel(session.requested_minutes)],
    ['Requested', dateTimeText(session.requested_at)],
  ];
  if (status === 'APPROVED') {
    facts.push(['Approved by', text(session.decided_by_name)]);
    facts.push(['Time left', expiresInLabel(session.expires_at)]);
  }
  const card = h(
    'section',
    { class: 'card', 'aria-labelledby': 'active-title' },
    h('h2', { id: 'active-title' }, 'Current support session'),
    definitionList(facts),
  );
  if (status === 'APPROVED') {
    card.append(
      h(
        'p',
        {},
        h('a', { class: 'button button--primary', href: '/', target: '_blank', rel: 'noopener' },
          "Open the firm's app (read-only)"),
      ),
      h('p', { class: 'notice' }, 'Everything you open is recorded for the firm.'),
    );
  }
  if (status === 'REQUESTED') {
    const cancel = h('button', { type: 'button', class: 'button' }, 'Cancel request');
    cancel.addEventListener('click', async () => {
      const { confirmed } = await confirmDialog({
        title: 'Cancel this support request?',
        body: 'The managing partner will no longer be able to approve it.',
        confirmLabel: 'Cancel request',
      });
      if (!confirmed) return;
      try {
        const id = encodeURIComponent(text(session.session_id));
        await api.post('/support-sessions/' + id + '/cancel');
        toast('Support request cancelled.', 'success');
        onChange();
      } catch (err) {
        if (handleAuthError(err)) return;
        toast(err.message, 'error');
      }
    });
    card.append(
      h('p', { class: 'muted' }, 'Waiting for the managing partner to approve or deny it.'),
      h('div', { class: 'actions' }, cancel),
    );
  }
  return card;
}

function requestForm(onChange) {
  const reason = h('textarea', { name: 'reason', class: 'input', rows: '3', required: true });
  const length = h(
    'select',
    { name: 'minutes', class: 'input' },
    ...lengthOptions().map((o) =>
      h('option', { value: String(o.value), selected: o.value === DEFAULT_MINUTES }, o.label),
    ),
  );
  const error = h('div', { 'aria-live': 'assertive' });
  const submit = h('button', { type: 'submit', class: 'button button--primary' }, 'Request access');
  const form = h(
    'form',
    { class: 'card form', novalidate: true, 'aria-labelledby': 'request-title' },
    h('h2', { id: 'request-title' }, 'Request support access'),
    h('p', { class: 'muted' }, 'The managing partner approves or denies the request.'),
    field('Reason', reason, 'At least ' + MIN_REASON_LENGTH + ' characters. The firm sees it.'),
    field('Length', length),
    error,
    h('div', { class: 'actions' }, submit),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const minutes = Number(length.value);
    const problem = validateSupportRequest(reason.value, minutes);
    if (problem) {
      error.replaceChildren(errorBox(problem));
      reason.focus();
      return;
    }
    error.replaceChildren();
    submit.disabled = true;
    try {
      await api.post('/support-sessions', { reason: reason.value.trim(), minutes });
      toast('Support access requested.', 'success');
      onChange();
    } catch (err) {
      if (handleAuthError(err)) return;
      error.replaceChildren(errorBox(err.message));
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

async function renderSupport(token) {
  setTitle('Support access');
  const [active, list] = await Promise.all([
    api.get('/support-sessions/active'),
    api.get('/support-sessions'),
  ]);
  if (token !== state.renderToken) return;
  const sessions = Array.isArray(list?.sessions) ? list.sessions : [];
  const reload = () => renderRoute();
  const current = active && typeof active === 'object' && text(active.session_id)
    ? activeSessionCard(active, reload)
    : requestForm(reload);
  const rows = sessions.map((s) => [
    dateTimeText(s.requested_at),
    text(s.reason),
    minutesLabel(s.requested_minutes),
    sessionStatusLabel(s.status),
    text(s.decided_by_name, '—'),
  ]);
  const history = rows.length
    ? table('Support session history', ['Requested', 'Reason', 'Length', 'Status', 'Decided by'], rows)
    : h('p', { class: 'muted' }, 'No support sessions yet.');
  show(
    h('h1', {}, 'Support access'),
    current,
    h('section', { class: 'card', 'aria-labelledby': 'history-title' },
      h('h2', { id: 'history-title' }, 'History'), history),
  );
}

// ---- Firm ----

function timezoneField(current) {
  const value = text(current);
  const known = US_TIMEZONES.some((z) => z.value === value);
  const select = h(
    'select',
    { name: 'timezone_choice', class: 'input' },
    ...US_TIMEZONES.map((z) => h('option', { value: z.value, selected: z.value === value }, z.label)),
    h('option', { value: '', selected: !known }, 'Other (type it below)'),
  );
  const other = textInput('timezone_other', known ? '' : value, {
    placeholder: 'For example Europe/London',
  });
  const otherField = field('Other time zone', other, 'An IANA time zone name.');
  otherField.hidden = known;
  select.addEventListener('change', () => {
    otherField.hidden = select.value !== '';
    if (!otherField.hidden) other.focus();
  });
  return {
    node: h('div', {}, field('Time zone', select), otherField),
    value: () => (select.value || other.value.trim()),
  };
}

async function renderFirm(token) {
  setTitle('Firm');
  const firm = await api.get('/firm');
  if (token !== state.renderToken) return;
  const name = textInput('name', firm?.name, { required: true, maxlength: '200' });
  const address = h('textarea', { name: 'address_lines', class: 'input', rows: '3' },
    textFromLines(firm?.address_lines));
  const phone = textInput('phone', firm?.phone, { autocomplete: 'off' });
  const zone = timezoneField(firm?.timezone);
  const error = h('div', { 'aria-live': 'assertive' });
  const save = h('button', { type: 'submit', class: 'button button--primary' }, 'Save firm');
  const form = h(
    'form',
    { class: 'card form', novalidate: true, 'aria-labelledby': 'firm-title' },
    h('h2', { id: 'firm-title' }, 'Firm setup'),
    field('Firm name', name),
    field('Address lines', address, 'One line per row.'),
    field('Phone', phone),
    zone.node,
    error,
    h('div', { class: 'actions' }, save),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const timezone = zone.value();
    if (!name.value.trim()) {
      error.replaceChildren(errorBox('Enter the firm name.'));
      name.focus();
      return;
    }
    if (!timezone) {
      error.replaceChildren(errorBox('Choose or enter a time zone.'));
      return;
    }
    error.replaceChildren();
    save.disabled = true;
    try {
      await api.put('/firm', {
        name: name.value.trim(),
        address_lines: address.value.split(/\r?\n/).map((l) => l.trim()).filter(Boolean),
        phone: phone.value.trim(),
        timezone,
      });
      toast('Firm saved.', 'success');
    } catch (err) {
      if (handleAuthError(err)) return;
      error.replaceChildren(errorBox(err.message));
    } finally {
      save.disabled = false;
    }
  });
  const edition = text(firm?.edition);
  show(
    h('h1', {}, 'Firm'),
    edition ? h('p', { class: 'muted' }, 'Edition: ' + edition) : null,
    form,
  );
}

// ---- Health ----

function yesNo(value, yes, no) {
  if (value === true) return yes;
  if (value === false) return no;
  return '';
}

async function renderHealth(token) {
  setTitle('Health');
  const data = await api.get('/health');
  if (token !== state.renderToken) return;
  const db = data?.database ?? {};
  const mig = data?.migrations ?? {};
  const disk = data?.disk ?? {};
  const dbText = [
    yesNo(db.ok, 'Reachable', 'Not reachable'),
    text(db.server_version),
    bytesLabel(db.size_bytes),
  ]
    .filter(Boolean)
    .join(' · ');
  const migText = [
    yesNo(mig.up_to_date, 'Up to date', 'Not up to date'),
    text(mig.current) ? 'current ' + text(mig.current) : '',
    text(mig.head) ? 'latest ' + text(mig.head) : '',
  ]
    .filter(Boolean)
    .join(' · ');
  const free = bytesLabel(disk.free_bytes);
  const total = bytesLabel(disk.total_bytes);
  const diskText = free ? free + ' free' + (total ? ' of ' + total : '') : '';
  const rawErrors = Array.isArray(data?.recent_errors) ? data.recent_errors : [];
  const errors = rawErrors.map((line) => text(line)).filter(Boolean);
  show(
    h('h1', {}, 'Health'),
    h(
      'section',
      { class: 'card', 'aria-labelledby': 'health-title' },
      h('h2', { id: 'health-title' }, 'System'),
      definitionList([
        ['Version', text(data?.version)],
        ['Edition', text(data?.edition)],
        ['Database', dbText],
        ['Migrations', migText],
        ['Disk', diskText],
      ]),
    ),
    h(
      'section',
      { class: 'card', 'aria-labelledby': 'errors-title' },
      h('h2', { id: 'errors-title' }, 'Recent errors'),
      errors.length
        ? h('pre', { class: 'log' }, errors.join('\n'))
        : h('p', { class: 'muted' }, 'No recent errors.'),
    ),
  );
}

// ---- Activity ----

async function renderActivity(token) {
  setTitle('Activity');
  const data = await api.get('/activity?limit=200');
  if (token !== state.renderToken) return;
  const rows = activityRows(data).map((row) => [
    dateTimeText(row?.occurred_at),
    activityKindLabel(row?.kind),
    text(row?.technician_name, '—'),
    text(row?.detail),
    text(row?.path),
  ]);
  const headers = ['When', 'What', 'Who', 'Detail', 'Page'];
  show(
    h('h1', {}, 'Activity'),
    h('p', { class: 'muted' }, 'Technician activity for this firm, newest first. The firm sees it too.'),
    rows.length
      ? h('div', { class: 'card' }, table('Technician activity', headers, rows))
      :h('p', { class: 'muted' }, 'No activity yet.'),
  );
}

// ---- Start ----

async function signOut() {
  try {
    await request(API + '/sign-out', jsonOptions('POST', {}));
  } catch {
    // The cookie is cleared either way.
  }
  setMe(null);
  renderSignIn('You are signed out.');
}

async function start() {
  $('sign-out').addEventListener('click', signOut);
  window.addEventListener('hashchange', () => renderRoute());
  try {
    const me = await api.get('/me');
    setMe(me);
    renderRoute();
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      renderSignIn();
      return;
    }
    show(h('h1', {}, 'Technician panel'), errorBox(err.message));
  }
}

start();
