// Pure logic for the Intake section (no DOM): board columns, hit badges and ordering, which actions
// are allowed, resolution checks and the request bodies. Follows docs/intake-rules.md.

export const STATUS_LABELS = {
  DRAFT: 'Draft',
  CONFLICT_CHECK: 'Conflict check',
  CLEARED: 'Cleared',
  WAIVED: 'Waived',
  DECLINED: 'Declined',
  ENGAGEMENT_SENT: 'Engagement sent',
  ENGAGED: 'Engaged',
  OPENED: 'Opened',
};

/** The board's columns, left to right. Cleared and Waived share one column. */
export const BOARD_COLUMNS = [
  { key: 'DRAFT', label: 'Draft', statuses: ['DRAFT'] },
  { key: 'CONFLICT_CHECK', label: 'Conflict check', statuses: ['CONFLICT_CHECK'] },
  { key: 'CLEARED', label: 'Cleared / Waived', statuses: ['CLEARED', 'WAIVED'] },
  { key: 'ENGAGEMENT_SENT', label: 'Engagement sent', statuses: ['ENGAGEMENT_SENT'] },
  { key: 'ENGAGED', label: 'Engaged', statuses: ['ENGAGED'] },
  { key: 'OPENED', label: 'Opened', statuses: ['OPENED'] },
  { key: 'DECLINED', label: 'Declined', statuses: ['DECLINED'] },
];

export const KIND_LABELS = { PERSON: 'Person', ORGANIZATION: 'Organization' };

export const ARRANGEMENTS = [
  { value: 'HOURLY', label: 'Hourly' },
  { value: 'FLAT_FEE', label: 'Flat fee' },
  { value: 'CONTINGENCY', label: 'Contingency' },
  { value: 'HYBRID', label: 'Hybrid' },
  { value: 'PRO_BONO', label: 'Pro bono' },
];

export const PARTY_ROLES = [
  { value: 'ADVERSE_PARTY', label: 'Adverse party' },
  { value: 'OPPOSING_COUNSEL', label: 'Opposing counsel' },
  { value: 'RELATED_ENTITY', label: 'Related entity' },
  { value: 'INSURER', label: 'Insurer' },
  { value: 'CO_DEFENDANT', label: 'Co-defendant' },
  { value: 'WITNESS', label: 'Witness' },
  { value: 'JUDGE', label: 'Judge' },
];

/** Hit kinds, most serious first, with their badge. */
export const HIT_KINDS = {
  CURRENT_CLIENT_ADVERSE: { label: 'Current client on the other side', tone: 'red', rank: 0 },
  FORMER_CLIENT_ADVERSE: { label: 'Former client', tone: 'amber', rank: 1 },
  ADVERSE_IN_OTHER_MATTER: { label: 'Adverse elsewhere', tone: 'amber', rank: 2 },
  SAME_PARTY_OTHER_SIDE: { label: 'Same party other side', tone: 'amber', rank: 3 },
  NAME_SIMILAR: { label: 'Similar name', tone: 'grey', rank: 4 },
};

export const HIDDEN_MATTER_TEXT = 'A matter you cannot see';

function text(value) {
  return value === null || value === undefined ? '' : String(value);
}

function humanize(code) {
  const words = text(code).replace(/_/g, ' ').toLowerCase().trim();
  return words ? words[0].toUpperCase() + words.slice(1) : '';
}

export function statusLabel(status) {
  return STATUS_LABELS[status] ?? humanize(status);
}

export function arrangementLabel(value) {
  return ARRANGEMENTS.find((a) => a.value === value)?.label ?? humanize(value);
}

export function roleLabel(role) {
  return PARTY_ROLES.find((r) => r.value === role)?.label ?? humanize(role);
}

/** The column key a status belongs to, or null for an unknown status. */
export function columnFor(status) {
  return BOARD_COLUMNS.find((column) => column.statuses.includes(status))?.key ?? null;
}

/** [{key, label, prospects}] for every column, newest prospect first. Unknown statuses are left out. */
export function groupByStatus(prospects) {
  const groups = BOARD_COLUMNS.map((column) => ({ key: column.key, label: column.label, prospects: [] }));
  for (const prospect of prospects ?? []) {
    const key = columnFor(prospect.status);
    const group = groups.find((g) => g.key === key);
    if (group) group.prospects.push(prospect);
  }
  for (const group of groups) {
    group.prospects.sort((a, b) => text(b.created_at).localeCompare(text(a.created_at)));
  }
  return groups;
}

/** {label, tone} for a hit kind; unknown kinds get a grey badge with their own name. */
export function kindBadge(kind) {
  const known = HIT_KINDS[kind];
  return known ? { label: known.label, tone: known.tone } : { label: humanize(kind) || 'Hit', tone: 'grey' };
}

function rankOf(kind) {
  return HIT_KINDS[kind]?.rank ?? Object.keys(HIT_KINDS).length;
}

/** Hits sorted by seriousness, then by score (highest first), then by matched name. Does not mutate. */
export function sortHits(hits) {
  return [...(hits ?? [])].sort(
    (a, b) =>
      rankOf(a.kind) - rankOf(b.kind) ||
      Number(b.score ?? 0) - Number(a.score ?? 0) ||
      text(a.matched_name).localeCompare(text(b.matched_name)),
  );
}

export function isResolved(hit) {
  return hit?.resolution === 'CLEARED' || hit?.resolution === 'WAIVED';
}

export function openHitCount(hits) {
  return (hits ?? []).filter((hit) => !isResolved(hit)).length;
}

/** '0.912' -> '91%'. Empty for a missing score. */
export function scoreText(score) {
  if (score === null || score === undefined || score === '') return '';
  const n = Number(score);
  if (!Number.isFinite(n)) return text(score);
  return Math.round(n * 100) + '%';
}

/** The existing matter of a hit as one line; a walled matter is never named. */
export function hitMatterText(hit) {
  if (hit?.hidden) return HIDDEN_MATTER_TEXT;
  const parts = [text(hit?.matter_number), text(hit?.matter_title)].filter(Boolean);
  const matter = parts.join(' ');
  const client = text(hit?.client_name);
  if (matter && client) return matter + ' (' + client + ')';
  if (matter) return matter;
  const count = currentClientText(hit?.open_matter_count);
  return count || client || 'No matter';
}

/** 2 -> 'Current client · 2 open matters'; empty when the count is missing. */
export function currentClientText(openMatterCount) {
  if (openMatterCount === null || openMatterCount === undefined || openMatterCount === '') return '';
  const n = Number(openMatterCount);
  if (!Number.isFinite(n)) return '';
  return 'Current client · ' + n + (n === 1 ? ' open matter' : ' open matters');
}

/** The resolutions offered for a hit: a current client on the other side can only be waived. */
export function resolutionOptions(hit) {
  return hit?.kind === 'CURRENT_CLIENT_ADVERSE' ? ['WAIVED'] : ['CLEARED', 'WAIVED'];
}

/** Error messages for a resolution form; empty when it can be sent. */
export function resolutionErrors(hit, form) {
  const errors = [];
  const resolution = form?.resolution;
  if (!resolutionOptions(hit).includes(resolution)) {
    errors.push(resolution === 'CLEARED' ? 'This hit can only be waived.' : 'Choose Clear or Waive.');
  }
  if (!text(form?.reason).trim()) errors.push('Give a reason.');
  if (resolution === 'WAIVED') {
    if (!text(form?.consent_by).trim()) errors.push('Say who gave consent.');
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text(form?.consent_on))) errors.push('Give the date consent was given.');
  }
  return errors;
}

/** The body for POST /api/intake/hits/{id}/resolve. */
export function resolutionPayload(form) {
  const body = { resolution: form.resolution, reason: text(form.reason).trim() };
  if (form.resolution === 'WAIVED') {
    body.consent_by = text(form.consent_by).trim();
    body.consent_on = text(form.consent_on);
  }
  return body;
}

/** 'Acme, Acme Inc.\nACME' -> ['Acme', 'Acme Inc.', 'ACME'] (comma or new line separated). */
export function parseAliases(value) {
  if (Array.isArray(value)) return value.map((a) => text(a).trim()).filter(Boolean);
  return text(value)
    .split(/[\n,;]/)
    .map((a) => a.trim())
    .filter(Boolean);
}

const AMOUNT_TERMS = {
  HOURLY: ['retainer_amount', 'budget_amount'],
  FLAT_FEE: ['flat_fee_amount', 'retainer_amount'],
  CONTINGENCY: ['contingency_percent'],
  HYBRID: ['hybrid_monthly_amount', 'hybrid_included_hours', 'hybrid_overage_rate', 'retainer_amount'],
  PRO_BONO: [],
};

export const TERM_LABELS = {
  scope: 'Scope of the work',
  retainer_amount: 'Retainer',
  budget_amount: 'Budget',
  flat_fee_amount: 'Flat fee',
  contingency_percent: 'Contingency percent',
  hybrid_monthly_amount: 'Monthly amount',
  hybrid_included_hours: 'Included hours',
  hybrid_overage_rate: 'Overage rate',
  payment_terms_days: 'Payment terms (days)',
};

/** The term fields shown for an arrangement, in order. */
export function termFields(arrangement) {
  const amounts = AMOUNT_TERMS[arrangement] ?? [];
  return arrangement === 'PRO_BONO' ? ['scope'] : ['scope', ...amounts, 'payment_terms_days'];
}

/** The terms object for an arrangement from form values; blank fields are left out. */
export function buildTerms(arrangement, values) {
  const terms = {};
  for (const key of termFields(arrangement)) {
    const raw = text(values?.[key]).trim();
    if (!raw) continue;
    terms[key] = key === 'payment_terms_days' ? Number.parseInt(raw, 10) : raw;
  }
  return terms;
}

const ADDRESS_FIELDS = ['address_line1', 'address_line2', 'city', 'region', 'postal_code', 'country'];

/** The body for POST/PATCH /api/intake/prospects from the form values. */
export function prospectPayload(values) {
  const body = {
    kind: values.kind || 'PERSON',
    name: text(values.name).trim(),
    aliases: parseAliases(values.aliases),
    contact_name: text(values.contact_name).trim() || null,
    email: text(values.email).trim() || null,
    phone: text(values.phone).trim() || null,
    practice_area: text(values.practice_area).trim() || null,
    matter_title: text(values.matter_title).trim() || null,
    responsible_attorney_id: values.responsible_attorney_id || null,
    billing_arrangement: values.billing_arrangement || null,
  };
  for (const key of ADDRESS_FIELDS) {
    const value = text(values[key]).trim();
    if (value) body[key] = value;
  }
  if (body.billing_arrangement) body.terms = buildTerms(body.billing_arrangement, values.terms ?? {});
  return body;
}

/** Error messages for the prospect form; empty when it can be sent. */
export function prospectErrors(values) {
  const errors = [];
  if (!text(values?.name).trim()) errors.push('Give the prospect a name.');
  const email = text(values?.email).trim();
  if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) errors.push('The email address is not valid.');
  const days = text(values?.terms?.payment_terms_days).trim();
  if (days && !/^\d+$/.test(days)) errors.push('The payment terms must be a whole number of days.');
  return errors;
}

const EDITABLE = ['DRAFT', 'CONFLICT_CHECK', 'CLEARED', 'WAIVED'];

/**
 * Which actions the prospect page offers.
 * search is the latest conflict search ({hits}) or null; permissions is the signed-in user's list.
 */
export function allowedActions(prospect, { search = null, permissions = [] } = {}) {
  const held = new Set(permissions ?? []);
  const intake = held.has('manage_conflicts') || held.has('open_close_matters');
  const status = prospect?.status;
  const editable = intake && EDITABLE.includes(status);
  const hits = search?.hits ?? [];
  const open = openHitCount(hits);
  const cleared = status === 'CLEARED' || status === 'WAIVED';
  let sendBlocked = '';
  if (!search) sendBlocked = 'Run a conflict search first.';
  else if (open > 0) sendBlocked = 'Resolve every hit first (' + open + ' open).';
  else if (!cleared) sendBlocked = 'The conflict search must be cleared or waived first.';
  return {
    edit: editable,
    editParties: editable,
    runSearch: editable,
    resolve: held.has('manage_conflicts') && (status === 'CONFLICT_CHECK' || cleared),
    showSend: intake && EDITABLE.includes(status),
    sendEngagement: intake && cleared && !sendBlocked,
    sendBlockedReason: sendBlocked,
    showEngagement: ['ENGAGEMENT_SENT', 'ENGAGED', 'OPENED'].includes(status),
    openMatter: held.has('open_close_matters') && status === 'ENGAGED',
  };
}

/** One line for the engagement letter's status: SENT is waiting, SIGNED is signed, DECLINED is declined. */
export function engagementText(engagement) {
  if (!engagement) return 'Not sent';
  const status = engagement.status;
  if (status === 'SIGNED') {
    return engagement.signer_name ? 'Signed by ' + engagement.signer_name : 'Signed';
  }
  if (status === 'DECLINED') {
    return engagement.decline_reason ? 'Declined: ' + engagement.decline_reason : 'Declined';
  }
  if (status === 'SENT') return 'Waiting for signature';
  return humanize(status) || 'Not sent';
}

/** Whether the client can still use the signing link. */
export function signingOpen(engagement) {
  return engagement?.status === 'SENT' && Boolean(engagement.signing_url);
}
