// File an email to a matter (docs/api-filing-settlements.md, docs/portal-rules.md Rules 12-15).
// Opened from Time review with import(). Pure logic lives in ./file-email-model.js.

import { ApiError } from '../api.js';
import { ensureStylesheet, h } from '../ui.js';
import {
  buildSampleEml,
  checkEmlFile,
  emailRows,
  errorText,
  filedMessage,
  matterLabel,
  pickSampleMatter,
  reasonLabel,
  suggestionMinutes,
  text,
} from './file-email-model.js';

const STYLESHEET = '/css/views/file-email.css';
let dialogCount = 0;

/** POST a multipart form with the same credentials as api.js; errors become ApiError with the API message. */
async function upload(path, form) {
  let response;
  try {
    response = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      body: form,
    });
  } catch {
    throw new ApiError('NETWORK_ERROR', 'Aegis could not reach its server. Check that Aegis is running.', 0);
  }
  let data = null;
  const body = await response.text();
  if (body) {
    try {
      data = JSON.parse(body);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    const code = data && typeof data.code === 'string' ? data.code : 'HTTP_' + response.status;
    const message =
      data && typeof data.message === 'string'
        ? data.message
        : 'The server answered with an error (' + response.status + ').';
    throw new ApiError(code, message, response.status);
  }
  return data;
}

function todayIso() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
}

/**
 * Open the dialog. api is the {get, post} wrapper of api.js, toast the ui.js toast, onFiled(filedEmail)
 * runs after a successful filing. firmTimezone is optional; it is looked up from GET /api/calendar.
 * demo shows the "Use a sample email" helper (demo edition only).
 */
export function openFileEmailDialog({ api, toast, onFiled, firmTimezone, demo = false } = {}) {
  ensureStylesheet(STYLESHEET);
  dialogCount += 1;
  const uid = 'fe-' + dialogCount;
  const opener = document.activeElement;
  const say = (message, kind) => {
    if (toast) toast(message, kind);
  };

  const state = {
    file: null,
    preview: null,
    matterId: '',
    results: [],
    busy: false,
    filed: null,
    zone: text(firmTimezone),
  };

  const dialog = h('dialog', {
    class: 'file-email',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': uid + '-title',
  });
  const errorBox = h('p', { class: 'file-email__error', role: 'alert' });
  const statusBox = h('p', { class: 'file-email__status', role: 'status', 'aria-live': 'polite' });
  const body = h('div', { class: 'file-email__body' });

  const input = h('input', {
    id: uid + '-file',
    type: 'file',
    accept: '.eml,message/rfc822',
    class: 'file-email__input',
  });
  input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    if (file) choose(file);
  });
  const drop = h(
    'div',
    { class: 'file-email__drop' },
    h('label', { for: uid + '-file', class: 'file-email__label' }, 'Choose an .eml file (at most 10 MB)'),
    input,
    h('p', { class: 'file-email__hint' }, 'or drop one email file here.'),
  );
  drop.addEventListener('dragover', (event) => {
    event.preventDefault();
    drop.classList.add('file-email__drop--over');
  });
  drop.addEventListener('dragleave', () => drop.classList.remove('file-email__drop--over'));
  drop.addEventListener('drop', (event) => {
    event.preventDefault();
    drop.classList.remove('file-email__drop--over');
    const files = event.dataTransfer ? event.dataTransfer.files : null;
    if (!files || files.length === 0) return;
    if (files.length > 1) {
      showError('Drop one email at a time.');
      return;
    }
    choose(files[0]);
  });

  const sampleBtn = demo
    ? h('button', { type: 'button', class: 'button file-email__sample' }, 'Use a sample email')
    : null;
  if (sampleBtn) sampleBtn.addEventListener('click', useSample);

  const fileBtn = h('button', { type: 'button', class: 'button button--primary' }, 'File');
  fileBtn.addEventListener('click', fileIt);
  const closeBtn = h('button', { type: 'button', class: 'button' }, 'Close');
  closeBtn.addEventListener('click', close);

  dialog.append(
    h('h2', { id: uid + '-title' }, 'File an email'),
    h('p', { class: 'file-email__intro' }, 'File an email to a matter. Filing adds a time suggestion.'),
    drop,
    sampleBtn ? h('div', { class: 'file-email__demo' }, sampleBtn, h('span', {}, 'Demo edition')) : null,
    errorBox,
    body,
    statusBox,
    h('div', { class: 'file-email__actions' }, fileBtn, closeBtn),
  );
  dialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    close();
  });
  document.body.append(dialog);
  if (dialog.showModal) dialog.showModal();
  else dialog.setAttribute('open', '');
  input.focus();
  draw();
  lookUpZone();

  function close() {
    if (dialog.open && dialog.close) dialog.close();
    dialog.remove();
    if (opener && opener.focus && opener.isConnected) opener.focus();
  }

  function showError(message) {
    errorBox.textContent = text(message);
  }

  async function lookUpZone() {
    if (state.zone || !api) return;
    try {
      const day = todayIso();
      const q = '?from=' + encodeURIComponent(day) + '&to=' + encodeURIComponent(day) + '&scope=mine';
      const cal = await api.get('/api/calendar' + q);
      state.zone = text(cal?.firm_timezone);
    } catch {
      state.zone = '';
    }
    if (state.preview) draw();
  }

  async function busy(fn) {
    if (state.busy) return;
    state.busy = true;
    draw();
    try {
      await fn();
    } catch (error) {
      showError(errorText(error));
    }
    state.busy = false;
    draw();
  }

  function choose(file) {
    showError('');
    statusBox.textContent = '';
    const problem = checkEmlFile(file);
    if (problem) {
      showError(problem);
      return;
    }
    state.file = file;
    state.preview = null;
    state.matterId = '';
    state.filed = null;
    busy(async () => {
      const form = new FormData();
      form.append('file', file, text(file.name, 'email.eml'));
      const preview = await upload('/api/email-filing/preview', form);
      state.preview = preview;
      const best = (preview?.matches ?? [])[0];
      state.matterId = text(best?.matter_id);
    });
  }

  async function searchMatters(q, limit = 10) {
    const path = '/api/time/matters?q=' + encodeURIComponent(q) + '&limit=' + limit;
    const data = await api.get(path);
    return Array.isArray(data?.matters) ? data.matters : [];
  }

  async function useSample() {
    showError('');
    let file = null;
    await busy(async () => {
      // The demo matter number comes from the matter search (the current results, else the first matters).
      const pool = state.results.length ? state.results : await searchMatters('', 20);
      const matter = pickSampleMatter(pool);
      if (!matter) {
        showError('There is no open matter to make a sample email for.');
        return;
      }
      const eml = buildSampleEml({ matterNumber: matter.matter_number, clientName: matter.client_name });
      file = new File([eml], 'sample-email.eml', { type: 'message/rfc822' });
    });
    if (file) choose(file);
  }

  function fileIt() {
    showError('');
    if (!state.file || !state.preview) {
      showError('Choose an email first.');
      return;
    }
    if (!state.matterId) {
      showError('Choose the matter to file it to.');
      return;
    }
    busy(async () => {
      const form = new FormData();
      form.append('file', state.file, text(state.file.name, 'email.eml'));
      form.append('matter_id', state.matterId);
      const filed = await upload('/api/email-filing', form);
      state.filed = filed;
      const message = filedMessage(suggestionMinutes(filed?.word_count ?? state.preview?.email?.word_count));
      statusBox.textContent = message;
      say(message, 'success');
      if (onFiled) await onFiled(filed);
    });
  }

  function matterOption(matter, note) {
    const id = text(matter?.matter_id);
    const radio = h('input', { type: 'radio', name: uid + '-matter', value: id, id: uid + '-m-' + id });
    radio.checked = id === state.matterId;
    radio.disabled = Boolean(state.filed);
    radio.addEventListener('change', () => {
      if (radio.checked) state.matterId = id;
    });
    return h(
      'li',
      { class: 'file-email__matter' },
      radio,
      h(
        'label',
        { for: uid + '-m-' + id },
        h('span', { class: 'file-email__matter-name' }, matterLabel(matter) || 'Matter'),
        note ? h('span', { class: 'file-email__reason' }, note) : null,
      ),
    );
  }

  function searchBox() {
    const search = h('input', {
      id: uid + '-search',
      type: 'search',
      class: 'file-email__search',
      autocomplete: 'off',
      placeholder: 'Matter number, title or client',
    });
    let timer = null;
    search.addEventListener('input', () => {
      if (timer) clearTimeout(timer);
      const q = search.value.trim();
      timer = setTimeout(async () => {
        if (!q) {
          state.results = [];
          drawResults();
          return;
        }
        try {
          state.results = await searchMatters(q);
        } catch (error) {
          showError(errorText(error));
          state.results = [];
        }
        drawResults();
      }, 250);
    });
    return h(
      'div',
      { class: 'file-email__search-row' },
      h('label', { for: uid + '-search' }, 'Search for another matter'),
      search,
    );
  }

  const resultsList = h('ul', { class: 'file-email__matters', 'aria-label': 'Search results' });
  let searchRow = null;

  function drawResults() {
    const suggested = new Set((state.preview?.matches ?? []).map((m) => text(m?.matter_id)));
    const others = state.results.filter((m) => !suggested.has(text(m?.matter_id)));
    const rows = others.map((m) => matterOption(m, ''));
    resultsList.replaceChildren(...rows);
    if (state.results.length && rows.length === 0) {
      resultsList.append(h('li', { class: 'muted' }, 'Only the suggested matters match.'));
    }
  }

  function draw() {
    fileBtn.disabled = state.busy || !state.preview || Boolean(state.filed);
    input.disabled = state.busy;
    if (sampleBtn) sampleBtn.disabled = state.busy;
    dialog.setAttribute('aria-busy', state.busy ? 'true' : 'false');
    if (state.busy && !state.preview) {
      body.replaceChildren(h('p', { class: 'muted' }, 'Reading the email…'));
      return;
    }
    if (!state.preview) {
      body.replaceChildren();
      return;
    }
    const email = state.preview.email ?? {};
    const matches = Array.isArray(state.preview.matches) ? state.preview.matches : [];
    const rows = emailRows(email, state.zone);
    const preview = text(email.body_preview);
    const previewEl = preview
      ? h('pre', { class: 'file-email__preview', tabindex: '0', 'aria-label': 'Body preview' }, preview)
      : null;
    drawResults();
    body.replaceChildren(
      h(
        'section',
        { class: 'file-email__email', 'aria-label': 'The email' },
        h('dl', {}, ...rows.map((r) => [h('dt', {}, r.label), h('dd', {}, r.value)])),
        previewEl,
      ),
      h(
        'fieldset',
        { class: 'file-email__choose' },
        h('legend', {}, 'File it to'),
        matches.length
          ? h(
              'ul',
              { class: 'file-email__matters', 'aria-label': 'Suggested matters' },
              ...matches.map((m) => matterOption(m, reasonLabel(m?.reason))),
            )
          : h('p', { class: 'muted' }, 'No matter was suggested. Search for the matter below.'),
        state.filed ? null : searchRow || (searchRow = searchBox()),
        resultsList,
      ),
    );
  }

  return { close, element: dialog };
}
