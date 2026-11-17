// Trust → Settlements: closing statements of contingency matters (list, detail, draft, send for
// signature, void, PDF) and payouts by statement line. Pure logic lives in ./settlements-model.js.
// API: docs/api-filing-settlements.md; accounts and matters: docs/api-trust.md.

import { api } from '../api.js';
import { ensureStylesheet, h } from '../ui.js';
import {
  PAYEE_KINDS,
  accountLabel,
  canPayOut,
  depositOptions,
  draftBody,
  emptyPayee,
  errorText,
  feeText,
  formFromStatement,
  instantLabel,
  lineKindLabel,
  lineRemaining,
  linesTotal,
  moneyText,
  previewOf,
  signerFrom,
  sortedLines,
  statusLabel,
  text,
  validateDraft,
  validatePayout,
  validateSigner,
} from './settlements-model.js';

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

const STATUS_TONES = { DRAFT: 'pill--gold', SENT: 'pill--navy', SIGNED: 'pill--sage', VOID: '' };

let dialogNo = 0;

/**
 * A modal form with role=dialog, a focus trap and Escape to cancel.
 * fields: [{name, label, kind: 'input'|'select'|'textarea', type, options: [[value, label]], value}].
 * validate(values) -> messages; submit(values) -> Promise (a thrown error is shown in the dialog).
 * Resolves true when submit succeeded, false when cancelled.
 */
function formDialog({ title, intro, fields, submitLabel, validate, submit }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    dialogNo += 1;
    const uid = 'stl-dialog-' + dialogNo;
    const controls = new Map();
    const rows = fields.map((field) => {
      const id = uid + '-' + field.name;
      let control;
      if (field.kind === 'select') {
        control = h(
          'select',
          { class: 'input', id, name: field.name },
          field.options.map(([value, label]) => h('option', { value }, label)),
        );
      } else if (field.kind === 'textarea') {
        control = h('textarea', { class: 'input', id, name: field.name, rows: '3' });
      } else {
        control = h('input', {
          class: 'input',
          id,
          name: field.name,
          type: field.type ?? 'text',
          inputmode: field.inputmode,
          autocomplete: field.autocomplete ?? 'off',
        });
      }
      control.value = text(field.value);
      if (field.required) control.setAttribute('aria-required', 'true');
      controls.set(field.name, control);
      return h('div', { class: 'stl__field' }, h('label', { for: id }, field.label), control);
    });
    const problems = h('ul', { class: 'stl__problems', role: 'alert' });
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submitButton = h('button', { type: 'submit', class: 'button button--primary' }, submitLabel);
    const form = h(
      'form',
      { class: 'stl__form', novalidate: true },
      intro ? h('p', { class: 'muted' }, intro) : null,
      rows,
      problems,
      h('div', { class: 'dialog__actions' }, cancelButton, submitButton),
    );
    const dialog = h(
      'dialog',
      {
        class: 'dialog stl__dialog',
        role: 'dialog',
        'aria-labelledby': uid + '-title',
        'aria-modal': 'true',
      },
      h('h2', { id: uid + '-title', class: 'dialog__title' }, title),
      form,
    );

    let done = false;
    let busy = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve(result);
    };
    const values = () => Object.fromEntries([...controls].map(([name, control]) => [name, control.value]));
    const show = (messages) =>
      problems.replaceChildren(...messages.map((message) => h('li', { class: 'error' }, message)));

    cancelButton.addEventListener('click', () => finish(false));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy) return;
      const current = values();
      const messages = validate ? validate(current) : [];
      show(messages);
      if (messages.length > 0) return;
      busy = true;
      submitButton.disabled = true;
      try {
        await submit(current);
        finish(true);
      } catch (error) {
        show([errorText(error)]);
        busy = false;
        submitButton.disabled = false;
      }
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(false);
    });
    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        finish(false);
        return;
      }
      if (event.key !== 'Tab') return;
      const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((node) => !node.disabled);
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });

    document.body.append(dialog);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    const firstControl = controls.values().next().value;
    (firstControl ?? submitButton).focus();
  });
}

function button(label, onclick, primary = false, extra = {}) {
  const cls = primary ? 'button button--primary' : 'button';
  return h('button', { type: 'button', class: cls, onclick, ...extra }, label);
}

function headRow(columns, numeric) {
  return h(
    'tr',
    {},
    columns.map((c, i) => h('th', { scope: 'col', class: numeric.has(i) ? 'trust__num' : null }, c)),
  );
}

function newTab(href, label) {
  return h('a', { class: 'button', href, target: '_blank', rel: 'noopener' }, label);
}

function statementPath(statement) {
  return '/api/settlements/' + encodeURIComponent(text(statement?.statement_id));
}

function pdfUrl(statement) {
  return statementPath(statement) + '/pdf';
}

/**
 * Render the Settlements tab into container. Returns {unmount}.
 * ctx: {api: {get, post}, me: {permissions}, toast, firmTimezone?}.
 */
export async function renderSettlementsPanel(container, ctx) {
  ensureStylesheet('/css/views/settlements.css');
  let alive = true;
  let loadNo = 0;
  const can = (permission) => (ctx.me?.permissions ?? []).includes(permission);
  const canWrite = can('trust_request_disbursement');
  const zone = text(ctx.firmTimezone ?? ctx.me?.firm_timezone);
  const say = (message, kind = 'info') => {
    if (typeof ctx.toast === 'function') ctx.toast(message, kind);
  };
  const put = (path, body) =>
    typeof ctx.api?.put === 'function' ? ctx.api.put(path, body) : api(path, { method: 'PUT', body });

  const state = {
    statements: [],
    matters: [], // GET /api/trust/matters rows (a matter may appear once per trust account)
    accounts: [],
    selected: null, // the Statement shown in detail
    signingUrls: new Map(), // statement_id -> signing_url from send
  };

  const root = h('section', { class: 'stl', 'aria-label': 'Closing statements' });
  container.replaceChildren(root);

  const matterRows = (matterId) => state.matters.filter((m) => m.matter_id === matterId);
  const matterOf = (matterId) => matterRows(matterId)[0] ?? null;
  const day = (instant) => instantLabel(instant, zone);

  function matterTitle(matterId) {
    const m = matterOf(matterId);
    if (!m) return 'Matter';
    return [text(m.matter_number), text(m.title)].filter(Boolean).join(' · ');
  }

  function statusPill(status) {
    const tone = STATUS_TONES[status] ?? '';
    return h('span', { class: 'pill stl__pill' + (tone ? ' ' + tone : '') }, statusLabel(status));
  }

  function message(textValue, kind = 'muted') {
    if (kind === 'error') return h('p', { class: 'error', role: 'alert' }, textValue);
    return h('p', { class: 'muted' }, textValue);
  }

  // ---- Loading ----

  async function load() {
    const token = ++loadNo;
    root.replaceChildren(message('Loading closing statements…'));
    let statements;
    let matters;
    try {
      [statements, matters] = await Promise.all([
        ctx.api.get('/api/settlements'),
        ctx.api.get('/api/trust/matters').catch(() => []),
      ]);
    } catch (error) {
      if (!alive || token !== loadNo) return false;
      root.replaceChildren(message(errorText(error), 'error'));
      return false;
    }
    let accounts = [];
    try {
      accounts = await ctx.api.get('/api/trust/accounts');
    } catch {
      accounts = [];
    }
    if (!alive || token !== loadNo) return false;
    state.statements = Array.isArray(statements) ? statements : [];
    state.matters = Array.isArray(matters) ? matters : [];
    state.accounts = Array.isArray(accounts) ? accounts : [];
    return true;
  }

  async function showList() {
    state.selected = null;
    if (await load()) drawList();
  }

  async function openStatement(statementId, focus = true) {
    const token = ++loadNo;
    root.replaceChildren(message('Loading the closing statement…'));
    try {
      const statement = await ctx.api.get('/api/settlements/' + encodeURIComponent(statementId));
      if (!alive || token !== loadNo) return;
      state.selected = statement;
      drawDetail(focus);
    } catch (error) {
      if (!alive || token !== loadNo) return;
      root.replaceChildren(backButton(), message(errorText(error), 'error'));
    }
  }

  function backButton() {
    return button('Back to all statements', () => showList());
  }

  // ---- List ----

  function drawList() {
    const head = h(
      'div',
      { class: 'stl__head' },
      h('h2', { id: 'stl-list-title' }, 'Closing statements'),
      canWrite
        ? button('New statement', () => drawForm(null), true)
        : null,
    );
    if (state.statements.length === 0) {
      root.replaceChildren(head, message('No closing statements yet.'));
      return;
    }
    const columns = ['Matter', 'Client', 'Gross', 'Fee', 'Client net', 'Status', 'Sent', 'Signed'];
    const numeric = new Set([2, 3, 4]);
    const table = h(
      'div',
      { class: 'trust__scroll' },
      h(
        'table',
        { class: 'trust__table stl__table', 'aria-labelledby': 'stl-list-title' },
        h('thead', {}, headRow(columns, numeric)),
        h('tbody', {}, state.statements.map(listRow)),
      ),
    );
    root.replaceChildren(head, table);
  }

  function listRow(s) {
    const m = matterOf(s.matter_id);
    const open = () => openStatement(s.statement_id);
    return h(
      'tr',
      {
        class: 'trust__row stl__row',
        tabindex: '0',
        'aria-label': 'Open the closing statement of ' + (text(m?.matter_number) || 'this matter'),
        onclick: open,
        onkeydown: (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            open();
          }
        },
      },
      h(
        'td',
        { class: 'trust__wrap' },
        h('span', { class: 'trust__mono' }, text(m?.matter_number)),
        ' ',
        text(m?.title),
      ),
      h('td', { class: 'trust__wrap' }, text(m?.client_name)),
      h('td', { class: 'trust__num' }, moneyText(s.gross_amount)),
      h('td', { class: 'trust__num' }, feeText(s)),
      h('td', { class: 'trust__num stl__net' }, moneyText(s.client_net)),
      h('td', {}, statusPill(s.status)),
      h('td', { class: 'trust__nowrap' }, day(s.sent_at)),
      h('td', { class: 'trust__nowrap' }, day(s.signed_at)),
    );
  }

  // ---- Detail ----

  function drawDetail(focus = false) {
    const s = state.selected;
    const m = matterOf(s.matter_id);
    const actions = [newTab(pdfUrl(s), 'View PDF')];
    if (canWrite && s.status === 'DRAFT') {
      actions.push(
        button('Edit draft', () => drawForm(s)),
        button('Send for signature', () => sendDialog(s), true),
      );
    }
    if (canWrite && (s.status === 'DRAFT' || s.status === 'SENT')) {
      actions.push(button('Void', () => voidDialog(s)));
    }
    actions.push(backButton());

    const title = h(
      'h2',
      { id: 'stl-detail-title', tabindex: '-1' },
      'Closing statement · ' + matterTitle(s.matter_id),
    );
    const facts = [
      ['Client', text(m?.client_name)],
      ['Status', statusPill(s.status)],
      ['Gross settlement', moneyText(s.gross_amount)],
      ['Fee', feeText(s)],
      ['Prepared', day(s.created_at)],
      ['Sent for signature', day(s.sent_at)],
      ['Signed', day(s.signed_at)],
      ['Void reason', text(s.void_reason)],
    ].filter(([, value]) => value !== '');
    const dl = h(
      'dl',
      { class: 'trust__totals stl__facts' },
      facts.flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, value)]),
    );

    const signing = state.signingUrls.get(s.statement_id);
    const signingNote =
      signing && s.status === 'SENT'
        ? h(
            'div',
            { class: 'card stl__signing', role: 'status' },
            h('p', {}, 'Sent for signature. The client signs from this link.'),
            newTab(signing, 'Open signing page'),
          )
        : null;
    const signedText =
      'The client signed this statement. Payouts must follow its lines; ' +
      'to change it, void it and prepare a new one.';
    const lockNote =
      s.status === 'SIGNED'
        ? message(signedText)
        : s.status === 'DRAFT'
          ? message('Until the client signs, no payout can name a line.')
          : null;

    root.replaceChildren(
      ...[
        h('div', { class: 'stl__head' }, title, h('div', { class: 'trust__actions' }, actions)),
        dl,
        signingNote,
        lockNote,
        linesTable(s),
      ].filter(Boolean),
    );
    if (focus) title.focus();
  }

  function linesTable(s) {
    const lines = sortedLines(s);
    const payable = canWrite && s.status === 'SIGNED';
    const totals = linesTotal(s);
    const columns = ['Kind', 'Payee', 'Description', 'Amount', 'Paid', 'Pending', 'Remaining'];
    if (payable) columns.push('Payout');
    const numeric = new Set([3, 4, 5, 6]);
    const rows = lines.map((line) => {
      const net = line.kind === 'CLIENT_NET';
      const payButton =
        payable && canPayOut(s, line)
          ? button('Pay out', () => payoutDialog(s, line), false, {
              'aria-label': 'Pay out ' + (text(line.payee) || lineKindLabel(line.kind)),
            })
          : null;
      const amount = moneyText(line.amount);
      return h(
        'tr',
        { class: net ? 'stl__line--net' : null },
        h('td', { class: 'trust__nowrap' }, lineKindLabel(line.kind)),
        h('td', { class: 'trust__wrap' }, text(line.payee)),
        h('td', { class: 'trust__wrap' }, text(line.description)),
        h('td', { class: 'trust__num' }, net ? h('strong', {}, amount) : amount),
        h('td', { class: 'trust__num' }, moneyText(line.paid)),
        h('td', { class: 'trust__num' }, moneyText(line.pending)),
        h('td', { class: 'trust__num' }, moneyText(lineRemaining(line))),
        payable ? h('td', { class: 'trust__nowrap' }, payButton) : null,
      );
    });
    const foot = h(
      'tfoot',
      {},
      h(
        'tr',
        {},
        h('th', { scope: 'row', colspan: '3' }, 'Total of the lines (equals the gross settlement)'),
        h('td', { class: 'trust__num' }, moneyText(totals.total)),
        h('td', { colspan: String(columns.length - 4) }, totals.balanced
          ? null
          : h('span', { class: 'error' }, 'Does not equal the gross of ' + moneyText(s.gross_amount))),
      ),
    );
    return h(
      'div',
      { class: 'trust__scroll' },
      h(
        'table',
        { class: 'trust__table stl__table', 'aria-label': 'Statement lines' },
        h('thead', {}, headRow(columns, numeric)),
        h('tbody', {}, rows),
        foot,
      ),
    );
  }

  // ---- Draft form (new or edit) ----

  function contingencyMatters() {
    const seen = new Set();
    return state.matters.filter((m) => {
      if (seen.has(m.matter_id)) return false;
      seen.add(m.matter_id);
      return true;
    });
  }

  function drawForm(statement) {
    const editing = Boolean(statement);
    const form = formFromStatement(statement);
    if (form.payees.length === 0) form.payees.push(emptyPayee('COST'));
    const uid = 'stl-form';
    const field = (id, label, control, hint) =>
      h(
        'div',
        { class: 'stl__field' },
        h('label', { for: id }, label),
        control,
        hint ? h('span', { class: 'muted stl__hint', id: id + '-hint' }, hint) : null,
      );

    // Matter and deposit
    const noDeposit = () => h('option', { value: '' }, 'None');
    const depositSelect = h('select', { class: 'input', id: uid + '-deposit' }, noDeposit());
    async function loadDeposits(matterId, selected = '') {
      depositSelect.replaceChildren(noDeposit());
      if (!matterId) return;
      try {
        const ledger = await ctx.api.get('/api/trust/matters/' + encodeURIComponent(matterId) + '/ledger');
        if (!alive) return;
        for (const option of depositOptions(ledger)) {
          depositSelect.append(h('option', { value: option.entry_id }, option.label));
        }
      } catch {
        // the deposit is optional; leave the list at None
      }
      depositSelect.value = selected;
      if (depositSelect.value !== selected) depositSelect.value = '';
      form.deposit_entry_id = depositSelect.value;
    }
    depositSelect.addEventListener('change', () => {
      form.deposit_entry_id = depositSelect.value;
    });

    let matterControl;
    if (editing) {
      matterControl = h('p', { class: 'stl__static', id: uid + '-matter' }, matterTitle(statement.matter_id));
    } else {
      matterControl = h(
        'select',
        {
          class: 'input',
          id: uid + '-matter',
          'aria-required': 'true',
          'aria-describedby': uid + '-matter-hint',
        },
        h('option', { value: '' }, 'Choose a matter'),
        contingencyMatters().map((m) => {
          const parts = [text(m.matter_number), text(m.title), text(m.client_name)];
          const label = parts.filter(Boolean).join(' · ');
          return h('option', { value: m.matter_id }, label);
        }),
      );
      matterControl.addEventListener('change', () => {
        form.matter_id = matterControl.value;
        loadDeposits(form.matter_id);
      });
    }

    // Gross and fee
    const amountInput = (id, value, onInput, extra = {}) => {
      const attrs = { class: 'input', id, type: 'text', inputmode: 'decimal', autocomplete: 'off', ...extra };
      const input = h('input', attrs);
      input.value = text(value);
      input.addEventListener('input', () => {
        onInput(input.value);
        updatePreview();
      });
      return input;
    };
    const grossInput = amountInput(uid + '-gross', form.gross, (v) => (form.gross = v), {
      'aria-required': 'true',
    });
    const percentInput = amountInput(uid + '-percent', form.fee_percent, (v) => (form.fee_percent = v));
    const feeAmountInput = amountInput(uid + '-fee-amount', form.fee_amount, (v) => (form.fee_amount = v));
    const percentField = field(uid + '-percent', 'Fee percent', percentInput, 'From 0 to 100, e.g. 33.3333');
    const fixedField = field(uid + '-fee-amount', 'Fixed fee', feeAmountInput);
    const basisRadio = (value, label) => {
      const id = uid + '-basis-' + value.toLowerCase();
      const radio = h('input', { type: 'radio', name: uid + '-basis', id, value });
      radio.checked = form.fee_basis === value;
      radio.addEventListener('change', () => {
        if (!radio.checked) return;
        form.fee_basis = value;
        drawBasis();
        updatePreview();
      });
      return h('span', { class: 'stl__radio' }, radio, h('label', { for: id }, label));
    };
    const basis = h(
      'fieldset',
      { class: 'stl__fieldset' },
      h('legend', {}, 'Fee'),
      h(
        'div',
        { class: 'stl__radios' },
        basisRadio('PERCENT', 'Percent of the gross'),
        basisRadio('FIXED', 'Fixed amount'),
      ),
      percentField,
      fixedField,
    );
    function drawBasis() {
      percentField.hidden = form.fee_basis !== 'PERCENT';
      fixedField.hidden = form.fee_basis !== 'FIXED';
    }
    drawBasis();

    // Payee rows
    const payeeBody = h('tbody', {});
    function drawPayees(focusRow = -1) {
      payeeBody.replaceChildren(
        ...form.payees.map((row, i) => {
          const n = i + 1;
          const kind = h(
            'select',
            { class: 'input', 'aria-label': 'Kind of row ' + n },
            PAYEE_KINDS.map((k) => h('option', { value: k }, lineKindLabel(k))),
          );
          kind.value = row.kind;
          kind.addEventListener('change', () => (row.kind = kind.value));
          const cell = (key, label, extra = {}) => {
            const input = h('input', {
              class: 'input',
              type: 'text',
              autocomplete: 'off',
              'aria-label': label + ' of row ' + n,
              ...extra,
            });
            input.value = text(row[key]);
            input.addEventListener('input', () => {
              row[key] = input.value;
              if (key === 'amount' || key === 'payee') updatePreview();
            });
            return input;
          };
          const remove = h(
            'button',
            {
              type: 'button',
              class: 'button',
              'aria-label': 'Remove row ' + n,
              onclick: () => {
                form.payees.splice(i, 1);
                drawPayees(Math.min(i, form.payees.length - 1));
                updatePreview();
                if (form.payees.length === 0) addButtons[0].focus();
              },
            },
            'Remove',
          );
          return h(
            'tr',
            {},
            h('td', {}, kind),
            h('td', {}, cell('payee', 'Payee')),
            h('td', {}, cell('description', 'Description')),
            h('td', {}, cell('amount', 'Amount', { inputmode: 'decimal', class: 'input stl__amount' })),
            h('td', {}, remove),
          );
        }),
      );
      if (focusRow >= 0) payeeBody.rows[focusRow]?.querySelector('select')?.focus();
    }
    const addButtons = [
      ['COST', 'Add cost'],
      ['LIEN', 'Add lien'],
      ['OTHER_PAYEE', 'Add other payee'],
    ].map(([kind, label]) =>
      h(
        'button',
        {
          type: 'button',
          class: 'button',
          onclick: () => {
            form.payees.push(emptyPayee(kind));
            drawPayees(form.payees.length - 1);
          },
        },
        label,
      ),
    );
    const payees = h(
      'fieldset',
      { class: 'stl__fieldset' },
      h('legend', {}, 'Costs, liens and other payees'),
      h(
        'div',
        { class: 'trust__scroll' },
        h(
          'table',
          { class: 'trust__table stl__payees' },
          h('thead', {}, headRow(['Kind', 'Payee', 'Description', 'Amount', ''], new Set([3]))),
          payeeBody,
        ),
      ),
      h('div', { class: 'trust__actions stl__add' }, addButtons),
    );
    drawPayees();

    // Live preview
    const preview = h('div', { class: 'card stl__preview', 'aria-live': 'polite', 'aria-label': 'Preview' });
    function updatePreview() {
      const p = previewOf(form);
      const rows = [
        ['Gross settlement', p.gross === null ? '' : moneyText(p.gross)],
        ['Fee', p.fee === null ? '' : moneyText(p.fee)],
        ['Costs, liens and other payees', moneyText(p.payees)],
      ];
      const totals = h(
        'dl',
        { class: 'trust__totals' },
        rows.flatMap(([label, value]) => [
          h('dt', {}, label),
          h('dd', { class: 'trust__num' }, value || '—'),
        ]),
        h('dt', {}, h('strong', {}, 'Client net')),
        h(
          'dd',
          { class: 'trust__num stl__net' + (p.negative ? ' stl__net--negative' : '') },
          h('strong', {}, p.net === null ? '—' : moneyText(p.net)),
        ),
      );
      const warning = p.negative
        ? h('p', { class: 'error', role: 'alert' }, 'The fee, costs and liens are more than the gross.')
        : null;
      preview.replaceChildren(...[h('h3', {}, 'Preview'), totals, warning].filter(Boolean));
    }
    updatePreview();

    // Actions
    const problems = h('ul', { class: 'stl__problems', role: 'alert' });
    const saveButton = h('button', { type: 'submit', class: 'button button--primary' }, 'Save draft');
    const cancelButton = h(
      'button',
      {
        type: 'button',
        class: 'button',
        onclick: () => (editing ? openStatement(statement.statement_id) : showList()),
      },
      'Cancel',
    );
    const formNode = h(
      'form',
      { class: 'stl__draft', novalidate: true, 'aria-labelledby': uid + '-title' },
      field(uid + '-matter', 'Contingency matter', matterControl, editing ? null : 'Contingency or hybrid only'),
      field(uid + '-deposit', 'Settlement deposit (optional)', depositSelect),
      field(uid + '-gross', 'Gross settlement', grossInput),
      basis,
      payees,
      preview,
      problems,
      h('div', { class: 'trust__actions' }, saveButton, cancelButton),
    );
    formNode.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && !event.defaultPrevented) {
        event.preventDefault();
        cancelButton.click();
      }
    });
    let busy = false;
    formNode.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (busy) return;
      const messages = validateDraft(form, { needMatter: !editing });
      problems.replaceChildren(...messages.map((m) => h('li', { class: 'error' }, m)));
      if (messages.length > 0) return;
      busy = true;
      saveButton.disabled = true;
      try {
        const saved = editing
          ? await put(statementPath(statement), draftBody(form, { withMatter: false }))
          : await ctx.api.post('/api/settlements', draftBody(form));
        if (!alive) return;
        say(editing ? 'Draft saved.' : 'Closing statement drafted.', 'success');
        state.selected = saved;
        if (!editing) {
          const fresh = await load();
          if (!alive || !fresh) return;
        }
        drawDetail(true);
      } catch (error) {
        if (!alive) return;
        problems.replaceChildren(h('li', { class: 'error' }, errorText(error)));
        busy = false;
        saveButton.disabled = false;
      }
    });

    const heading = editing ? 'Edit draft closing statement' : 'New closing statement';
    const title = h('h2', { id: uid + '-title', tabindex: '-1' }, heading);
    root.replaceChildren(h('div', { class: 'stl__head' }, title), formNode);
    if (editing) loadDeposits(statement.matter_id, form.deposit_entry_id);
    (editing ? grossInput : matterControl).focus();
  }

  // ---- Dialogs ----

  async function signerPrefill(statement) {
    const m = matterOf(statement.matter_id);
    const clientName =
      text(m?.client_name) || text(sortedLines(statement).find((l) => l.kind === 'CLIENT_NET')?.payee);
    let accounts = [];
    if (m && text(m.client_id) && can('record_payments')) {
      try {
        accounts = await ctx.api.get('/api/portal-accounts?client_id=' + encodeURIComponent(m.client_id));
      } catch {
        accounts = [];
      }
    }
    return signerFrom(accounts, clientName);
  }

  async function sendDialog(statement) {
    const signer = await signerPrefill(statement);
    if (!alive) return;
    let result = null;
    const ok = await formDialog({
      title: 'Send for signature',
      intro: 'The client signs this exact version. After sending, the amounts cannot be changed.',
      submitLabel: 'Send for signature',
      fields: [
        {
          name: 'signer_name',
          label: 'Signer name',
          value: signer.signer_name,
          required: true,
          autocomplete: 'name',
        },
        {
          name: 'signer_email',
          label: 'Signer email',
          type: 'email',
          value: signer.signer_email,
          required: true,
          autocomplete: 'email',
        },
      ],
      validate: validateSigner,
      submit: async (v) => {
        result = await ctx.api.post(statementPath(statement) + '/send', {
          signer_name: v.signer_name.trim(),
          signer_email: v.signer_email.trim(),
        });
      },
    });
    if (!ok || !alive) return;
    const url = text(result?.signing_url);
    if (url) state.signingUrls.set(statement.statement_id, url);
    say('Sent for signature.', 'success');
    if (result?.statement) {
      state.selected = result.statement;
      drawDetail(true);
    } else {
      openStatement(statement.statement_id);
    }
  }

  async function voidDialog(statement) {
    let voided = null;
    const ok = await formDialog({
      title: 'Void this closing statement',
      intro: 'A void statement stays on record. To settle again, prepare a new statement.',
      submitLabel: 'Void statement',
      fields: [{ name: 'reason', label: 'Reason', kind: 'textarea', required: true }],
      validate: (v) => (text(v.reason) ? [] : ['Give a reason.']),
      submit: async (v) => {
        voided = await ctx.api.post(statementPath(statement) + '/void', {
          reason: v.reason.trim(),
        });
      },
    });
    if (!ok || !alive) return;
    say('Closing statement voided.', 'success');
    state.signingUrls.delete(statement.statement_id);
    if (voided?.statement_id) {
      state.selected = voided;
      drawDetail(true);
    } else {
      openStatement(statement.statement_id);
    }
  }

  function payoutAccounts(matterId) {
    const ids = matterRows(matterId).map((m) => m.bank_account_id);
    const byId = new Map(state.accounts.map((a) => [a.bank_account_id, a]));
    const options = ids.map((id) => {
      const account = byId.get(id);
      const row = matterRows(matterId).find((m) => m.bank_account_id === id);
      return [id, account ? accountLabel(account) : text(row?.account_name) || 'Trust account'];
    });
    if (options.length === 0) {
      return state.accounts
        .filter((a) => a.is_active !== false)
        .map((a) => [a.bank_account_id, accountLabel(a)]);
    }
    return options;
  }

  async function payoutDialog(statement, line) {
    const remaining = lineRemaining(line);
    const accounts = payoutAccounts(statement.matter_id);
    const payee = text(line.payee) || lineKindLabel(line.kind);
    let result = null;
    const ok = await formDialog({
      title: 'Pay out: ' + payee,
      intro:
        'Left on this line: ' + moneyText(remaining) + '. It waits for approval like any trust payment.',
      submitLabel: 'Request payout',
      fields: [
        {
          name: 'bank_account_id',
          label: 'Trust bank account',
          kind: 'select',
          options: [['', 'Choose an account'], ...accounts],
          value: accounts.length > 0 ? accounts[0][0] : '',
        },
        { name: 'amount', label: 'Amount', inputmode: 'decimal', value: remaining, required: true },
        { name: 'memo', label: 'Memo', value: 'Pay ' + payee },
      ],
      validate: (v) => validatePayout(v, remaining),
      submit: async (v) => {
        result = await ctx.api.post('/api/settlement-lines/' + encodeURIComponent(line.line_id) + '/payout', {
          bank_account_id: v.bank_account_id,
          amount: v.amount.replace(/,/g, '').trim(),
          memo: v.memo.trim(),
        });
      },
    });
    if (!ok || !alive) return;
    const pending = result?.status === 'PENDING';
    say(pending ? 'Payout requested; it waits for approval.' : 'Payout posted to the ledger.', 'success');
    openStatement(statement.statement_id, false);
  }

  await showList();
  return {
    unmount() {
      alive = false;
      loadNo += 1;
      root.remove();
    },
  };
}
