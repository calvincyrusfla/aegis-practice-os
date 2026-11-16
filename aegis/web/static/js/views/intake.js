// Intake: the prospects board, the New intake form, and the prospect page with its parties, conflict
// search and resolution, engagement letter and opening the matter. Pure logic is in
// ../intake/intake-model.js. Follows docs/intake-rules.md.

import { formatDate } from '../format.js';
import { ensureStylesheet, h } from '../ui.js';
import {
  ARRANGEMENTS,
  KIND_LABELS,
  PARTY_ROLES,
  TERM_LABELS,
  allowedActions,
  arrangementLabel,
  engagementText,
  groupByStatus,
  hitMatterText,
  isResolved,
  kindBadge,
  openHitCount,
  parseAliases,
  prospectErrors,
  prospectPayload,
  resolutionErrors,
  resolutionOptions,
  resolutionPayload,
  roleLabel,
  scoreText,
  signingOpen,
  sortHits,
  statusLabel,
  termFields,
} from '../intake/intake-model.js';

const BASE = '/api/intake';

let cleanup = null;

// Matter numbers returned by open-matter, kept for the prospect page shown right after opening.
const openedNumbers = new Map();

export function unmount() {
  if (cleanup) cleanup();
  cleanup = null;
}

function date(value) {
  if (!value) return '';
  try {
    return formatDate(value);
  } catch {
    return String(value);
  }
}

function txt(value) {
  return value === null || value === undefined ? '' : String(value);
}

function prospectPath(id) {
  return BASE + '/prospects/' + encodeURIComponent(id);
}

/** '#/intake/<id>' -> '<id>'; '#/intake' -> null. */
function prospectIdFromHash(hash) {
  const parts = String(hash ?? '').replace(/^#\/?/, '').split(/[?]/)[0].split('/');
  return parts[0] === 'intake' && parts[1] ? decodeURIComponent(parts[1]) : null;
}

function statusPill(status) {
  return h('span', { class: 'pill intake__status intake__status--' + txt(status).toLowerCase() }, statusLabel(status));
}

function hitBadge(kind) {
  const badge = kindBadge(kind);
  return h('span', { class: 'intake__badge intake__badge--' + badge.tone }, badge.label);
}

// ---- Modal form dialog ----

const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

/**
 * Show a modal form. onSubmit() returns true to close, or throws to show the error inside the dialog.
 * Resolves to true when submitted, false when cancelled.
 */
function formDialog({ title, content, submitLabel, onSubmit, validate = () => [] }) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const titleId = 'intake-dialog-' + Math.random().toString(36).slice(2);
    const errorBox = h('div', { class: 'intake__errors', role: 'alert' });
    const cancelButton = h('button', { type: 'button', class: 'button' }, 'Cancel');
    const submitButton = h('button', { type: 'submit', class: 'button button--primary' }, submitLabel);
    const form = h(
      'form',
      { class: 'intake__dialog-form', novalidate: true },
      content,
      errorBox,
      h('div', { class: 'dialog__actions' }, cancelButton, submitButton),
    );
    const dialog = h(
      'dialog',
      { class: 'dialog intake__dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      h('h2', { id: titleId, class: 'dialog__title' }, title),
      form,
    );
    let done = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      if (dialog.open) dialog.close();
      dialog.remove();
      if (previous && typeof previous.focus === 'function') previous.focus();
      resolve(result);
    };
    const showErrors = (errors) => {
      errorBox.replaceChildren(...errors.map((e) => h('p', { class: 'error' }, e)));
    };
    cancelButton.addEventListener('click', () => finish(false));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (submitButton.disabled) return;
      const errors = validate();
      showErrors(errors);
      if (errors.length) return;
      submitButton.disabled = true;
      try {
        const ok = await onSubmit();
        if (ok !== false) finish(true);
      } catch (error) {
        showErrors([error && error.message ? error.message : String(error)]);
      } finally {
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
      const items = [...dialog.querySelectorAll(FOCUSABLE)].filter((n) => !n.disabled && !n.hidden);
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
    const firstField = form.querySelector('input, select, textarea');
    (firstField ?? cancelButton).focus();
  });
}

let fieldNo = 0;

/** A labelled field; returns {wrap, input}. */
function field(label, input, { wide = false } = {}) {
  if (!input.id) input.id = 'intake-field-' + ++fieldNo;
  const wrap = h(
    'div',
    { class: 'intake__field' + (wide ? ' intake__field--wide' : '') },
    h('label', { for: input.id }, label),
    input,
  );
  return { wrap, input };
}

function textInput(value, attrs = {}) {
  return h('input', { class: 'input', type: 'text', value: txt(value), ...attrs });
}

function select(options, value, attrs = {}) {
  const el = h(
    'select',
    { class: 'input', ...attrs },
    ...options.map((o) => h('option', { value: o.value, selected: o.value === value ? true : null }, o.label)),
  );
  el.value = value ?? '';
  return el;
}

/** The prospect form fields (create and edit). Returns {node, read}. */
function prospectForm(prospect, timekeepers) {
  const p = prospect ?? {};
  const kind = select(
    Object.entries(KIND_LABELS).map(([value, label]) => ({ value, label })),
    p.kind ?? 'ORGANIZATION',
  );
  const name = textInput(p.name, { required: true, autocomplete: 'off' });
  const aliases = h('textarea', { class: 'input', rows: '2' }, (p.aliases ?? []).join('\n'));
  const contact = textInput(p.contact_name, { autocomplete: 'off' });
  const contactField = field('Contact name (the person who will sign)', contact);
  function showContact() {
    contactField.wrap.hidden = kind.value !== 'ORGANIZATION';
  }
  kind.addEventListener('change', showContact);
  showContact();
  const email = textInput(p.email, { type: 'email' });
  const phone = textInput(p.phone, { type: 'tel' });
  const address1 = textInput(p.address_line1);
  const city = textInput(p.city);
  const region = textInput(p.region);
  const postal = textInput(p.postal_code);
  const area = textInput(p.practice_area);
  const title = textInput(p.matter_title);
  const people = [...timekeepers];
  if (p.responsible_attorney_id && !people.some((t) => t.id === p.responsible_attorney_id)) {
    people.push({ id: p.responsible_attorney_id, name: p.responsible_attorney_name || 'Current attorney' });
  }
  const attorney = select(
    [{ value: '', label: 'Choose…' }, ...people.map((t) => ({ value: t.id, label: t.name }))],
    p.responsible_attorney_id ?? '',
  );
  const arrangement = select([{ value: '', label: 'Choose…' }, ...ARRANGEMENTS], p.billing_arrangement ?? '');
  const termsBox = h('fieldset', { class: 'intake__terms' });
  const termInputs = {};
  const termValues = { ...(p.terms ?? {}) };

  function drawTerms() {
    for (const [key, input] of Object.entries(termInputs)) termValues[key] = input.value;
    for (const key of Object.keys(termInputs)) delete termInputs[key];
    const keys = arrangement.value ? termFields(arrangement.value) : [];
    termsBox.hidden = keys.length === 0;
    termsBox.replaceChildren(
      h('legend', {}, 'Terms'),
      ...keys.map((key) => {
        const input =
          key === 'scope'
            ? h('textarea', { class: 'input', rows: '2' }, txt(termValues[key]))
            : textInput(termValues[key], { inputmode: key === 'payment_terms_days' ? 'numeric' : 'decimal' });
        termInputs[key] = input;
        return field(TERM_LABELS[key] ?? key, input, { wide: key === 'scope' }).wrap;
      }),
    );
  }
  arrangement.addEventListener('change', drawTerms);
  drawTerms();

  const node = h(
    'div',
    { class: 'intake__form' },
    field('Kind', kind).wrap,
    field('Name', name).wrap,
    field('Aliases and former names (one per line)', aliases, { wide: true }).wrap,
    contactField.wrap,
    field('Email', email).wrap,
    field('Phone', phone).wrap,
    field('Address', address1, { wide: true }).wrap,
    field('City', city).wrap,
    field('State or region', region).wrap,
    field('Postal code', postal).wrap,
    field('Practice area', area).wrap,
    field('Matter title', title, { wide: true }).wrap,
    field('Responsible attorney', attorney).wrap,
    field('Billing arrangement', arrangement).wrap,
    termsBox,
  );

  function read() {
    const terms = {};
    for (const [key, input] of Object.entries(termInputs)) terms[key] = input.value;
    return {
      kind: kind.value,
      name: name.value,
      aliases: aliases.value,
      contact_name: kind.value === 'ORGANIZATION' ? contact.value : '',
      email: email.value,
      phone: phone.value,
      address_line1: address1.value,
      city: city.value,
      region: region.value,
      postal_code: postal.value,
      practice_area: area.value,
      matter_title: title.value,
      responsible_attorney_id: attorney.value,
      billing_arrangement: arrangement.value,
      terms,
    };
  }
  return { node, read };
}

// ---- The view ----

export async function render(container, ctx) {
  unmount();
  ensureStylesheet('/css/views/intake.css');
  let alive = true;
  cleanup = () => {
    alive = false;
  };
  const permissions = ctx.me?.permissions ?? [];
  const canIntake = permissions.includes('manage_conflicts') || permissions.includes('open_close_matters');
  const fail = (error) => ctx.toast(error && error.message ? error.message : String(error), 'error');

  const root = h('div', { class: 'intake' });
  container.replaceChildren(root);

  let timekeepersPromise = null;
  function timekeepers() {
    if (!timekeepersPromise) {
      const self = ctx.me?.user_id ? [{ id: ctx.me.user_id, name: ctx.me.full_name ?? 'Me' }] : [];
      timekeepersPromise = ctx.api
        .get('/api/reports/options')
        .then((options) => (options?.timekeepers?.length ? options.timekeepers : self))
        .catch(() => self);
    }
    return timekeepersPromise;
  }

  const id = prospectIdFromHash(typeof window !== 'undefined' ? window.location.hash : '');
  if (id) await showProspect(id);
  else await showBoard();

  // ---- Board ----

  async function showBoard() {
    const boardEl = h('div', { class: 'intake__board' }, h('p', { class: 'muted' }, 'Loading prospects…'));
    const newButton = canIntake
      ? h('button', { type: 'button', class: 'button button--primary', onclick: () => newIntake() }, 'New intake')
      : null;
    root.replaceChildren(
      h('div', { class: 'intake__head' }, h('h1', { class: 'intake__title' }, 'Intake'), newButton),
      boardEl,
    );
    let prospects;
    try {
      prospects = await ctx.api.get(BASE + '/prospects');
    } catch (error) {
      if (!alive) return;
      boardEl.replaceChildren(h('p', { class: 'error', role: 'alert' }, error.message ?? String(error)));
      return;
    }
    if (!alive) return;
    const groups = groupByStatus(prospects ?? []);
    boardEl.replaceChildren(
      ...groups.map((group) => {
        const headingId = 'intake-col-' + group.key.toLowerCase();
        return h(
          'section',
          { class: 'intake__column', 'aria-labelledby': headingId },
          h(
            'h2',
            { class: 'intake__column-title', id: headingId },
            group.label,
            h('span', { class: 'intake__count' }, String(group.prospects.length)),
          ),
          group.prospects.length
            ? h('ul', { class: 'intake__cards' }, ...group.prospects.map((p) => h('li', {}, card(p))))
            : h('p', { class: 'muted intake__empty' }, 'None'),
        );
      }),
    );
  }

  function card(prospect) {
    const hits = Number(prospect.open_hits ?? 0);
    return h(
      'a',
      {
        class: 'intake__card',
        href: '#/intake/' + encodeURIComponent(prospect.prospect_id),
        'aria-label':
          prospect.name + (prospect.matter_title ? ', ' + prospect.matter_title : '') +
          (hits ? ', ' + hits + (hits === 1 ? ' open conflict hit' : ' open conflict hits') : ''),
      },
      h(
        'span',
        { class: 'intake__card-top' },
        h('span', { class: 'intake__card-name' }, prospect.name),
        hits
          ? h('span', { class: 'intake__hits-badge', title: hits + ' open conflict hits' }, String(hits))
          : null,
      ),
      prospect.matter_title ? h('span', { class: 'intake__card-meta' }, prospect.matter_title) : null,
      h(
        'span',
        { class: 'intake__card-meta muted' },
        [prospect.practice_area, prospect.responsible_attorney_name, date(prospect.created_at)]
          .filter(Boolean)
          .join(' · '),
      ),
      prospect.status === 'WAIVED' || prospect.status === 'CLEARED' ? statusPill(prospect.status) : null,
    );
  }

  async function newIntake() {
    const people = await timekeepers();
    if (!alive) return;
    const form = prospectForm(null, people);
    let created = null;
    const ok = await formDialog({
      title: 'New intake',
      content: form.node,
      submitLabel: 'Create intake',
      validate: () => prospectErrors(form.read()),
      onSubmit: async () => {
        created = await ctx.api.post(BASE + '/prospects', prospectPayload(form.read()));
        return true;
      },
    });
    if (!ok || !alive || !created) return;
    ctx.toast('Intake created for ' + created.name + '.', 'success');
    ctx.navigate('#/intake/' + encodeURIComponent(created.prospect_id));
  }

  // ---- Prospect page ----

  async function showProspect(prospectId) {
    root.replaceChildren(h('p', { class: 'muted' }, 'Loading the prospect…'));
    const path = prospectPath(prospectId);
    let prospect;
    let parties;
    let search;
    let engagement;
    try {
      [prospect, parties, search, engagement] = await Promise.all([
        ctx.api.get(path),
        ctx.api.get(path + '/parties'),
        ctx.api.get(path + '/conflict-search'),
        ctx.api.get(path + '/engagement').catch(() => null),
      ]);
    } catch (error) {
      if (!alive) return;
      root.replaceChildren(
        backLink(),
        h('p', { class: 'error', role: 'alert' }, error.message ?? String(error)),
      );
      return;
    }
    if (!alive) return;
    const page = { prospect, parties: parties ?? [], search: search ?? null, engagement: engagement ?? null };
    const reload = () => (alive ? showProspect(prospectId) : null);
    const actions = allowedActions(page.prospect, { search: page.search, permissions });

    root.replaceChildren(
      backLink(),
      h(
        'div',
        { class: 'intake__head' },
        h('h1', { class: 'intake__title' }, page.prospect.name),
        statusPill(page.prospect.status),
      ),
      h(
        'div',
        { class: 'intake__page' },
        h(
          'div',
          { class: 'intake__col' },
          detailsCard(page, actions, reload),
          partiesCard(page, actions, reload),
        ),
        h(
          'div',
          { class: 'intake__col' },
          conflictCard(page, actions, reload),
          engagementCard(page, actions, reload),
        ),
      ),
    );
  }

  function backLink() {
    return h('a', { class: 'intake__back', href: '#/intake' }, '← All prospects');
  }

  function detailsCard(page, actions, reload) {
    const p = page.prospect;
    const address = [p.address_line1, p.address_line2, [p.city, p.region, p.postal_code].filter(Boolean).join(' ')]
      .filter(Boolean)
      .join(', ');
    const rows = [
      ['Kind', KIND_LABELS[p.kind] ?? txt(p.kind)],
      ['Aliases', (p.aliases ?? []).join(', ')],
      ...(p.kind === 'ORGANIZATION' ? [['Contact name (signs the letter)', p.contact_name]] : []),
      ['Email', p.email],
      ['Phone', p.phone],
      ['Address', address],
      ['Practice area', p.practice_area],
      ['Matter title', p.matter_title],
      ['Responsible attorney', p.responsible_attorney_name],
      ['Billing arrangement', p.billing_arrangement ? arrangementLabel(p.billing_arrangement) : ''],
      ...Object.entries(p.terms ?? {})
        .filter(([key, value]) => TERM_LABELS[key] && value !== null && value !== undefined && value !== '')
        .map(([key, value]) => [TERM_LABELS[key], txt(value)]),
    ];
    const edit = actions.edit
      ? h('button', { type: 'button', class: 'button', onclick: () => editProspect(p, reload) }, 'Edit details')
      : null;
    return h(
      'section',
      { class: 'card intake__card-section', 'aria-labelledby': 'intake-details' },
      h('div', { class: 'intake__section-head' }, h('h2', { id: 'intake-details' }, 'Details'), edit),
      h(
        'dl',
        { class: 'intake__details' },
        ...rows.flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, txt(value) || '—')]),
      ),
    );
  }

  async function editProspect(prospect, reload) {
    const people = await timekeepers();
    if (!alive) return;
    const form = prospectForm(prospect, people);
    const ok = await formDialog({
      title: 'Edit ' + prospect.name,
      content: form.node,
      submitLabel: 'Save',
      validate: () => prospectErrors(form.read()),
      onSubmit: async () => {
        await ctx.api.patch(prospectPath(prospect.prospect_id), prospectPayload(form.read()));
        return true;
      },
    });
    if (!ok || !alive) return;
    ctx.toast('Details saved.', 'success');
    reload();
  }

  function partiesCard(page, actions, reload) {
    const pid = page.prospect.prospect_id;
    const list = page.parties.length
      ? h(
          'ul',
          { class: 'intake__parties' },
          ...page.parties.map((party) => {
            const partyId = party.party_id ?? party.prospect_party_id;
            return h(
              'li',
              { class: 'intake__party' },
              h(
                'span',
                { class: 'intake__party-name' },
                party.name,
                party.aliases?.length ? h('span', { class: 'muted' }, ' (also ' + party.aliases.join(', ') + ')') : null,
              ),
              h('span', { class: 'pill' }, roleLabel(party.role)),
              actions.editParties
                ? h(
                    'button',
                    {
                      type: 'button',
                      class: 'button intake__small',
                      'aria-label': 'Remove ' + party.name,
                      onclick: async (event) => {
                        const button = event.currentTarget;
                        button.disabled = true;
                        try {
                          await ctx.api.del(prospectPath(pid) + '/parties/' + encodeURIComponent(partyId));
                          ctx.toast(party.name + ' removed. Run the conflict search again.', 'info');
                          reload();
                        } catch (error) {
                          fail(error);
                          button.disabled = false;
                        }
                      },
                    },
                    'Remove',
                  )
                : null,
            );
          }),
        )
      : h('p', { class: 'muted' }, 'No parties yet. Add the adverse party, opposing counsel and anyone connected.');

    let addForm = null;
    if (actions.editParties) {
      const name = textInput('', { autocomplete: 'off' });
      const role = select(PARTY_ROLES, 'ADVERSE_PARTY');
      const aliases = textInput('', { placeholder: 'Comma separated' });
      const add = h('button', { type: 'submit', class: 'button' }, 'Add party');
      addForm = h(
        'form',
        { class: 'intake__add-party', 'aria-label': 'Add a party' },
        field('Party name', name).wrap,
        field('Role', role).wrap,
        field('Aliases', aliases).wrap,
        add,
      );
      addForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (!name.value.trim()) {
          ctx.toast('Give the party a name.', 'error');
          name.focus();
          return;
        }
        add.disabled = true;
        try {
          await ctx.api.post(prospectPath(pid) + '/parties', {
            name: name.value.trim(),
            role: role.value,
            aliases: parseAliases(aliases.value),
          });
          reload();
        } catch (error) {
          fail(error);
          add.disabled = false;
        }
      });
    }
    return h(
      'section',
      { class: 'card intake__card-section', 'aria-labelledby': 'intake-parties' },
      h('h2', { id: 'intake-parties' }, 'Parties'),
      list,
      addForm,
    );
  }

  function conflictCard(page, actions, reload) {
    const pid = page.prospect.prospect_id;
    const run = actions.runSearch
      ? h(
          'button',
          {
            type: 'button',
            class: 'button button--primary',
            onclick: async (event) => {
              const button = event.currentTarget;
              button.disabled = true;
              button.textContent = 'Searching…';
              try {
                const result = await ctx.api.post(prospectPath(pid) + '/conflict-search', {});
                const count = (result?.hits ?? []).length;
                ctx.toast(count ? count + (count === 1 ? ' hit' : ' hits') + ' found.' : 'No hits found.', 'info');
                reload();
              } catch (error) {
                fail(error);
                button.disabled = false;
                button.textContent = 'Run conflict search';
              }
            },
          },
          page.search ? 'Run conflict search again' : 'Run conflict search',
        )
      : null;

    const body = [];
    if (!page.search) {
      body.push(h('p', { class: 'muted' }, 'No conflict search has been run for this intake.'));
    } else {
      const hits = sortHits(page.search.hits);
      const open = openHitCount(hits);
      body.push(
        h(
          'p',
          { class: 'muted' },
          'Run ' + date(page.search.run_at) + (page.search.run_by_name ? ' by ' + page.search.run_by_name : '') +
            '. ' + hits.length + (hits.length === 1 ? ' hit' : ' hits') + ', ' + open + ' open.',
        ),
      );
      if (page.prospect.status === 'DRAFT') {
        body.push(
          h('p', { class: 'intake__warning' }, 'The intake changed after this search. Run the search again.'),
        );
      }
      if (hits.length) {
        body.push(h('ul', { class: 'intake__hits' }, ...hits.map((hit) => hitRow(hit, actions, reload))));
      }
    }
    return h(
      'section',
      { class: 'card intake__card-section', 'aria-labelledby': 'intake-conflicts' },
      h('div', { class: 'intake__section-head' }, h('h2', { id: 'intake-conflicts' }, 'Conflict search'), run),
      ...body,
    );
  }

  function hitRow(hit, actions, reload) {
    const resolved = isResolved(hit);
    const resolution = resolved
      ? h(
          'p',
          { class: 'intake__resolution' },
          h('strong', {}, hit.resolution === 'WAIVED' ? 'Waived' : 'Cleared'),
          hit.resolution_reason ? ': ' + hit.resolution_reason : '',
          hit.resolution === 'WAIVED' && hit.consent_by
            ? ' Consent by ' + hit.consent_by + (hit.consent_on ? ' on ' + date(hit.consent_on) : '') + '.'
            : '',
          hit.resolved_by_name ? ' — ' + hit.resolved_by_name + (hit.resolved_at ? ', ' + date(hit.resolved_at) : '') : '',
        )
      : null;
    const resolve =
      !resolved && actions.resolve
        ? h('button', { type: 'button', class: 'button', onclick: () => resolveHit(hit, reload) }, 'Resolve')
        : null;
    return h(
      'li',
      { class: 'intake__hit' + (resolved ? ' intake__hit--resolved' : '') },
      h(
        'div',
        { class: 'intake__hit-top' },
        hitBadge(hit.kind),
        h('span', { class: 'intake__hit-name' }, hit.matched_name),
        h('span', { class: 'intake__score', title: 'Similarity score' }, scoreText(hit.score)),
        resolved ? h('span', { class: 'pill pill--good' }, 'Resolved') : h('span', { class: 'pill' }, 'Open'),
      ),
      h(
        'p',
        { class: 'intake__hit-meta' },
        'Searched ' + txt(hit.searched_name) + ' · ',
        hit.hidden ? h('em', {}, hitMatterText(hit)) : hitMatterText(hit),
        !hit.hidden && hit.existing_role ? ' · ' + roleLabel(hit.existing_role) : '',
      ),
      resolution,
      resolve,
    );
  }

  async function resolveHit(hit, reload) {
    const options = resolutionOptions(hit);
    const choice = select(
      options.map((value) => ({ value, label: value === 'WAIVED' ? 'Waive (consent obtained)' : 'Clear (not the same)' })),
      options[0],
    );
    const reason = h('textarea', { class: 'input', rows: '3' });
    const consentBy = textInput('');
    const consentOn = h('input', { class: 'input', type: 'date' });
    const consentFields = h(
      'div',
      { class: 'intake__form' },
      field('Consent given by', consentBy).wrap,
      field('Consent date', consentOn).wrap,
    );
    const syncConsent = () => {
      consentFields.hidden = choice.value !== 'WAIVED';
    };
    choice.addEventListener('change', syncConsent);
    syncConsent();
    const read = () => ({
      resolution: choice.value,
      reason: reason.value,
      consent_by: consentBy.value,
      consent_on: consentOn.value,
    });
    const content = h(
      'div',
      {},
      h(
        'p',
        { class: 'intake__dialog-hit' },
        hitBadge(hit.kind),
        ' ',
        txt(hit.matched_name),
        ' — ',
        hitMatterText(hit),
      ),
      hit.kind === 'CURRENT_CLIENT_ADVERSE'
        ? h('p', { class: 'muted' }, 'A current client on the other side can only be waived with informed written consent.')
        : null,
      field('Resolution', choice).wrap,
      field('Reason', reason, { wide: true }).wrap,
      consentFields,
    );
    const ok = await formDialog({
      title: 'Resolve hit',
      content,
      submitLabel: 'Resolve',
      validate: () => resolutionErrors(hit, read()),
      onSubmit: async () => {
        await ctx.api.post(BASE + '/hits/' + encodeURIComponent(hit.hit_id) + '/resolve', resolutionPayload(read()));
        return true;
      },
    });
    if (!ok || !alive) return;
    ctx.toast('Hit resolved.', 'success');
    reload();
  }

  function engagementCard(page, actions, reload) {
    const p = page.prospect;
    const pid = p.prospect_id;
    const eng = page.engagement;
    const body = [];

    if (actions.showSend) {
      const reasonId = 'intake-send-reason';
      const blocked = !actions.sendEngagement;
      body.push(
        h(
          'button',
          {
            type: 'button',
            class: 'button button--primary',
            disabled: blocked,
            'aria-describedby': blocked && actions.sendBlockedReason ? reasonId : null,
            onclick: async (event) => {
              const button = event.currentTarget;
              button.disabled = true;
              try {
                await ctx.api.post(prospectPath(pid) + '/engagement', {});
                ctx.toast('Engagement letter sent. It is in Settings → Outbox.', 'success');
                reload();
              } catch (error) {
                fail(error);
                button.disabled = false;
              }
            },
          },
          'Send engagement letter',
        ),
      );
      if (blocked && actions.sendBlockedReason) {
        body.push(h('p', { class: 'muted', id: reasonId }, actions.sendBlockedReason));
      }
    }

    if (eng) {
      body.push(
        h(
          'dl',
          { class: 'intake__details' },
          h('dt', {}, 'Status'),
          h('dd', {}, engagementText(eng)),
          h('dt', {}, 'Sent'),
          h('dd', {}, date(eng.sent_at) || '—'),
          eng.completed_at ? h('dt', {}, 'Completed') : null,
          eng.completed_at ? h('dd', {}, date(eng.completed_at)) : null,
        ),
      );
      const links = [
        h(
          'a',
          { class: 'button', href: prospectPath(pid) + '/engagement.pdf', target: '_blank', rel: 'noopener' },
          'Engagement letter (PDF)',
        ),
      ];
      if (signingOpen(eng)) {
        links.push(
          h(
            'a',
            { class: 'button', href: eng.signing_url, target: '_blank', rel: 'noopener' },
            ctx.me?.is_demo ? 'Open the signing page (the client’s view)' : 'Open the signing page',
          ),
        );
      }
      body.push(h('div', { class: 'intake__links' }, ...links));
      if (signingOpen(eng) && ctx.me?.is_demo) {
        body.push(
          h(
            'p',
            { class: 'muted' },
            'Demo: this is the page the client would reach from the email. Sign or decline there, then come back.',
          ),
        );
      }
    } else if (!actions.showSend) {
      body.push(h('p', { class: 'muted' }, 'No engagement letter.'));
    }

    if (actions.openMatter) {
      body.push(
        h(
          'button',
          {
            type: 'button',
            class: 'button button--primary',
            onclick: async (event) => {
              const button = event.currentTarget;
              button.disabled = true;
              try {
                const opened = await ctx.api.post(prospectPath(pid) + '/open-matter', {});
                ctx.toast('Matter ' + txt(opened?.matter_number) + ' opened.', 'success');
                if (opened?.matter_number) openedNumbers.set(pid, opened.matter_number);
                reload();
              } catch (error) {
                fail(error);
                button.disabled = false;
              }
            },
          },
          'Open the matter',
        ),
      );
    }

    if (p.status === 'OPENED' && p.opened_matter_id) {
      const number = openedNumbers.get(pid) ?? p.opened_matter_number ?? p.matter_number ?? '';
      body.push(
        h(
          'p',
          { class: 'intake__opened' },
          'The matter is open: ',
          h(
            'a',
            { href: '#/matters/' + encodeURIComponent(p.opened_matter_id) },
            number ? 'Matter ' + number : 'Go to the matter',
          ),
        ),
      );
    }

    return h(
      'section',
      { class: 'card intake__card-section', 'aria-labelledby': 'intake-engagement' },
      h('h2', { id: 'intake-engagement' }, 'Engagement'),
      ...body,
    );
  }
}
