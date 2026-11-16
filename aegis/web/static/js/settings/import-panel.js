// Settings → Import from Timeslips: 1 upload (issues by file and row), 2 dry run with the tie-out
// report, 3 commit. Pure logic lives in ./import-model.js.

import { confirmDialog, h, localIsoDate } from '../ui.js';
import { formatDate } from '../format.js';
import {
  FIGURES,
  commitState,
  countIssues,
  cutoverProblem,
  defaultCutover,
  figureOf,
  formatFigure,
  importIdOf,
  isError,
  isZero,
  issueSummary,
  matterLabel,
  missingFiles,
  rowDiffers,
  rowLabel,
  sampleHref,
  severityLabel,
  severityOf,
  sortFiles,
  sortIssues,
  statusLabel,
  text,
  tieoutBanner,
  tieoutHref,
  uploadFields,
} from './import-model.js';

const BASE = '/api/migration';

function messageOf(error) {
  return error instanceof Error ? error.message : text(error) || 'Something went wrong.';
}

/** POST a multipart form; resolves to the JSON body or throws an Error with the server's message. */
async function postForm(path, form) {
  let response;
  try {
    response = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      body: form,
    });
  } catch {
    throw new Error('Aegis could not reach its server. Check that Aegis is running.');
  }
  let data = null;
  try {
    const body = await response.text();
    data = body ? JSON.parse(body) : null;
  } catch {
    data = null;
  }
  if (!response.ok) {
    const message = data && typeof data.message === 'string' ? data.message : 'The upload failed (' + response.status + ').';
    const error = new Error(message);
    error.code = data && typeof data.code === 'string' ? data.code : 'HTTP_' + response.status;
    throw error;
  }
  return data ?? {};
}

function safeDate(iso) {
  try {
    return formatDate(iso);
  } catch {
    return text(iso);
  }
}

export async function renderImportPanel(container, ctx) {
  let alive = true;
  const demo = Boolean(ctx.me?.is_demo);
  const state = {
    importId: '',
    status: '',
    files: [],
    issues: [],
    cutover: defaultCutover(null, localIsoDate()),
    dryRunIssues: [],
    tieout: null,
    commitResult: null,
    busy: '',
  };

  const step1 = h('section', { class: 'import__step', 'aria-labelledby': 'import-step-1' });
  const step2 = h('section', { class: 'import__step', 'aria-labelledby': 'import-step-2' });
  const step3 = h('section', { class: 'import__step', 'aria-labelledby': 'import-step-3' });
  const live = h('p', { class: 'import__live', role: 'status', 'aria-live': 'polite' });
  container.replaceChildren(
    h(
      'div',
      { class: 'import' },
      h(
        'p',
        { class: 'muted' },
        'Bring a Timeslips export into Aegis: upload the nine files, fix what the issues list shows, run a dry run until it ties out to the cent, then commit.',
      ),
      live,
      step1,
      step2,
      step3,
    ),
  );

  function announce(message) {
    live.textContent = text(message);
  }

  function resetAfterUpload(data) {
    state.importId = importIdOf(data);
    state.status = text(data?.status);
    state.files = Array.isArray(data?.files) ? data.files : [];
    state.issues = Array.isArray(data?.issues) ? data.issues : [];
    // The control totals (balances.csv) are as of a date; the cutover has to match it.
    state.cutover = defaultCutover(data?.balances_as_of, localIsoDate());
    state.dryRunIssues = [];
    state.tieout = null;
    state.commitResult = null;
  }

  // ---- Step 1: upload ----

  const fileInput = h('input', {
    type: 'file',
    id: 'import-files',
    class: 'import__file-input',
    multiple: true,
    accept: '.csv,.zip,text/csv,application/zip',
    'aria-describedby': 'import-files-hint',
  });
  const uploadProblem = h('p', { class: 'error', role: 'alert', hidden: true });
  const dropZone = h(
    'div',
    { class: 'import__drop' },
    h('label', { for: 'import-files', class: 'import__drop-label' }, 'Choose the export files'),
    fileInput,
    h(
      'p',
      { id: 'import-files-hint', class: 'muted import__drop-hint' },
      'Drop the nine CSV files (clients, matters, timekeepers, activities, slips, invoices, payments, trust, balances) or one .zip holding them here, or choose them with the button.',
    ),
  );
  const uploadResult = h('div', { class: 'import__upload-result' });

  function showUploadProblem(message) {
    uploadProblem.textContent = text(message);
    uploadProblem.hidden = !message;
  }

  async function sendFields(fields) {
    const form = new FormData();
    for (const { field, file } of fields) form.append(field, file, text(file.name) || field);
    state.busy = 'upload';
    showUploadProblem('');
    drawBusy();
    announce('Uploading…');
    try {
      const data = await postForm(BASE + '/imports', form);
      if (!alive) return;
      resetAfterUpload(data);
      announce('Uploaded. ' + issueSummary(state.issues) + '.');
    } catch (error) {
      if (!alive) return;
      showUploadProblem(messageOf(error));
      announce('');
    } finally {
      if (alive) {
        state.busy = '';
        drawAll();
      }
    }
  }

  function uploadFiles(files) {
    const { fields, problem } = uploadFields(files);
    if (problem) {
      showUploadProblem(problem);
      return;
    }
    sendFields(fields);
  }

  async function uploadSample(withErrors) {
    state.busy = 'upload';
    showUploadProblem('');
    drawBusy();
    announce('Fetching the sample files…');
    let blob;
    try {
      const response = await fetch(sampleHref(withErrors), { credentials: 'same-origin' });
      if (!response.ok) throw new Error('The sample files could not be fetched (' + response.status + ').');
      blob = await response.blob();
    } catch (error) {
      if (!alive) return;
      state.busy = '';
      showUploadProblem(messageOf(error));
      announce('');
      drawAll();
      return;
    }
    if (!alive) return;
    const name = withErrors ? 'timeslips-sample-with-mistakes.zip' : 'timeslips-sample.zip';
    const file = typeof File === 'function' ? new File([blob], name, { type: 'application/zip' }) : blob;
    if (!file.name) file.name = name;
    await sendFields([{ field: 'archive', file }]);
  }

  fileInput.addEventListener('change', () => {
    const files = [...(fileInput.files ?? [])];
    fileInput.value = '';
    if (files.length > 0) uploadFiles(files);
  });
  for (const type of ['dragenter', 'dragover']) {
    dropZone.addEventListener(type, (event) => {
      event.preventDefault();
      if (state.busy) return;
      dropZone.classList.add('import__drop--over');
    });
  }
  dropZone.addEventListener('dragleave', (event) => {
    if (event.relatedTarget && dropZone.contains(event.relatedTarget)) return;
    dropZone.classList.remove('import__drop--over');
  });
  dropZone.addEventListener('drop', (event) => {
    event.preventDefault();
    dropZone.classList.remove('import__drop--over');
    if (state.busy) return;
    const files = [...(event.dataTransfer?.files ?? [])];
    if (files.length > 0) uploadFiles(files);
  });

  const sampleButton = demo
    ? h('button', { type: 'button', class: 'button', onclick: () => uploadSample(false) }, 'Use the sample files')
    : null;
  const sampleErrorsButton = demo
    ? h('button', { type: 'button', class: 'button', onclick: () => uploadSample(true) }, 'Sample with mistakes')
    : null;

  step1.append(
    ...[
      h('h2', { id: 'import-step-1' }, '1. Upload the export'),
      dropZone,
      demo
        ? h(
            'div',
            { class: 'import__actions' },
            sampleButton,
            sampleErrorsButton,
            h('span', { class: 'muted' }, 'Synthetic Marlow & Pierce files for trying the import.'),
          )
        : null,
      uploadProblem,
      uploadResult,
    ].filter(Boolean),
  );

  function drawIssues(issues, caption) {
    const sorted = sortIssues(issues);
    if (sorted.length === 0) return h('p', { class: 'muted' }, 'No issues found.');
    return h(
      'div',
      { class: 'import__scroll' },
      h(
        'table',
        { class: 'import__table' },
        h('caption', { class: 'import__caption' }, caption + ': ' + issueSummary(sorted)),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            ...['File', 'Row', 'Column', 'Severity', 'Message'].map((label) =>
              h('th', { scope: 'col', class: label === 'Row' ? 'import__num' : null }, label),
            ),
          ),
        ),
        h(
          'tbody',
          {},
          ...sorted.map((issue) =>
            h(
              'tr',
              { class: isError(issue) ? 'import__issue import__issue--error' : 'import__issue import__issue--' + severityOf(issue) },
              h('td', { class: 'import__nowrap' }, text(issue.file)),
              h('td', { class: 'import__num' }, rowLabel(issue.row)),
              h('td', {}, text(issue.column)),
              h('td', {}, h('span', { class: 'import__sev import__sev--' + severityOf(issue) }, severityLabel(issue))),
              h(
                'td',
                {},
                text(issue.message),
                issue.code ? h('span', { class: 'import__code muted' }, ' ' + text(issue.code)) : null,
              ),
            ),
          ),
        ),
      ),
    );
  }

  function drawUpload() {
    for (const button of [sampleButton, sampleErrorsButton]) if (button) button.disabled = Boolean(state.busy);
    fileInput.disabled = Boolean(state.busy);
    if (!state.importId) {
      uploadResult.replaceChildren();
      return;
    }
    const files = sortFiles(state.files);
    const missing = missingFiles(files.map((file) => file.name));
    uploadResult.replaceChildren(
      ...[
      h(
        'p',
        { class: 'import__status' },
        'Import status: ',
        h('strong', {}, statusLabel(state.status)),
        state.cutover && state.tieout ? ' · cutover ' + safeDate(state.cutover) : null,
      ),
      h(
        'div',
        { class: 'import__scroll' },
        h(
          'table',
          { class: 'import__table import__files' },
          h('caption', { class: 'import__caption' }, 'Files'),
          h('thead', {}, h('tr', {}, h('th', { scope: 'col' }, 'File'), h('th', { scope: 'col', class: 'import__num' }, 'Rows'))),
          h(
            'tbody',
            {},
            ...files.map((file) =>
              h('tr', {}, h('td', {}, text(file.name)), h('td', { class: 'import__num' }, text(file.rows))),
            ),
            files.length === 0 ? h('tr', {}, h('td', { colspan: '2', class: 'muted' }, 'No files were read.')) : null,
          ),
        ),
      ),
      missing.length > 0 && files.length > 0 ? h('p', { class: 'muted' }, 'Not in the upload: ' + missing.join(', ') + '.') : null,
      drawIssues(state.issues, 'Issues'),
      ].filter(Boolean),
    );
  }

  // ---- Step 2: dry run ----

  const cutoverInput = h('input', {
    type: 'date',
    id: 'import-cutover',
    class: 'input',
    value: state.cutover,
    'aria-describedby': 'import-cutover-hint',
    onchange: (event) => {
      state.cutover = event.target.value;
      drawDryRunForm();
    },
  });
  const dryRunButton = h('button', { type: 'submit', class: 'button button--primary' }, 'Run the dry run');
  const dryRunProblem = h('p', { class: 'error', role: 'alert', hidden: true });
  const dryRunHint = h('p', { class: 'muted' });
  const dryRunResult = h('div', { class: 'import__dry-result' });
  const dryRunForm = h(
    'form',
    {
      class: 'import__form',
      onsubmit: (event) => {
        event.preventDefault();
        runDryRun();
      },
    },
    h(
      'div',
      { class: 'import__field' },
      h('label', { for: 'import-cutover', class: 'import__label' }, 'Cutover date'),
      cutoverInput,
      h('span', { id: 'import-cutover-hint', class: 'muted import__hint' }, 'The last day of a month. Everything on or before it is history.'),
    ),
    dryRunButton,
  );
  step2.append(
    h('h2', { id: 'import-step-2' }, '2. Dry run and tie-out'),
    demo
      ? h('p', { class: 'muted' }, 'The dry run imports into a temporary sandbox firm and rolls it back; the demo data is not touched.')
      : h('p', { class: 'muted' }, 'The dry run imports inside a transaction and rolls it back, so nothing is saved.'),
    dryRunForm,
    dryRunHint,
    dryRunProblem,
    dryRunResult,
  );

  function uploadErrors() {
    return countIssues(state.issues).errors;
  }

  function drawDryRunForm() {
    if (cutoverInput.value !== state.cutover) cutoverInput.value = state.cutover;
    let hint = '';
    if (!state.importId) hint = 'Upload the export first.';
    else if (state.status === 'COMMITTED') hint = 'This import has been committed.';
    else if (uploadErrors() > 0) hint = 'Fix the errors in the files and upload them again before the dry run.';
    else hint = cutoverProblem(state.cutover);
    dryRunHint.textContent = hint;
    dryRunHint.hidden = !hint;
    dryRunButton.disabled = Boolean(hint) || Boolean(state.busy);
    cutoverInput.disabled = !state.importId || state.status === 'COMMITTED' || Boolean(state.busy);
    dryRunButton.textContent = state.busy === 'dry-run' ? 'Running…' : state.tieout ? 'Run the dry run again' : 'Run the dry run';
  }

  async function runDryRun() {
    const problem = cutoverProblem(state.cutover);
    if (problem || !state.importId) return;
    state.busy = 'dry-run';
    dryRunProblem.hidden = true;
    drawBusy();
    announce('Running the dry run…');
    try {
      const data = await ctx.api.post(BASE + '/imports/' + encodeURIComponent(state.importId) + '/dry-run', {
        cutover: state.cutover,
      });
      if (!alive) return;
      state.status = text(data?.status);
      state.dryRunIssues = Array.isArray(data?.issues) ? data.issues : [];
      state.tieout = data?.tieout ?? null;
      state.commitResult = null;
      announce(tieoutBanner(state.tieout).title + '.');
    } catch (error) {
      if (!alive) return;
      dryRunProblem.textContent = messageOf(error);
      dryRunProblem.hidden = false;
      announce('');
    } finally {
      if (alive) {
        state.busy = '';
        drawAll();
      }
    }
  }

  function figureCells(row, figure, header) {
    const value = figureOf(row, figure.key);
    const cell = header ? 'th' : 'td';
    return [
      h(cell, { class: 'import__num' }, formatFigure(value.timeslips, figure.kind)),
      h(cell, { class: 'import__num' }, formatFigure(value.aegis, figure.kind)),
      h(
        cell,
        { class: 'import__num' + (value.differs ? ' import__diff' : '') },
        formatFigure(value.difference, figure.kind),
        value.differs ? h('span', { class: 'import__sr' }, ' (differs)') : null,
      ),
    ];
  }

  function drawTotals(totals) {
    return h(
      'div',
      { class: 'import__scroll' },
      h(
        'table',
        { class: 'import__table import__totals' },
        h('caption', { class: 'import__caption' }, 'Firm totals'),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            h('th', { scope: 'col' }, 'Figure'),
            h('th', { scope: 'col', class: 'import__num' }, 'Timeslips'),
            h('th', { scope: 'col', class: 'import__num' }, 'Aegis'),
            h('th', { scope: 'col', class: 'import__num' }, 'Difference'),
          ),
        ),
        h(
          'tbody',
          {},
          ...FIGURES.map((figure) => h('tr', {}, h('th', { scope: 'row' }, figure.label), ...figureCells(totals, figure, false))),
        ),
      ),
    );
  }

  function drawMatters(rows) {
    return h(
      'div',
      { class: 'import__scroll' },
      h(
        'table',
        { class: 'import__table import__matters' },
        h('caption', { class: 'import__caption' }, 'Per matter'),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            h('th', { scope: 'col', rowspan: '2' }, 'Matter'),
            ...FIGURES.map((figure) => h('th', { scope: 'colgroup', colspan: '3', class: 'import__group' }, figure.label)),
          ),
          h(
            'tr',
            {},
            ...FIGURES.flatMap(() => [
              h('th', { scope: 'col', class: 'import__num' }, 'Timeslips'),
              h('th', { scope: 'col', class: 'import__num' }, 'Aegis'),
              h('th', { scope: 'col', class: 'import__num' }, 'Difference'),
            ]),
          ),
        ),
        h(
          'tbody',
          {},
          ...rows.map((row) =>
            h(
              'tr',
              { class: rowDiffers(row) ? 'import__row--differs' : null },
              h(
                'th',
                { scope: 'row', class: 'import__nowrap' },
                matterLabel(row),
                row.found === false ? h('span', { class: 'import__missing' }, ' Not in Aegis') : null,
              ),
              ...FIGURES.flatMap((figure) => figureCells(row, figure, false)),
            ),
          ),
          rows.length === 0
            ? h('tr', {}, h('td', { colspan: String(1 + FIGURES.length * 3), class: 'muted' }, 'No matters in the export.'))
            : null,
        ),
      ),
    );
  }

  function drawCounts(counts) {
    return h(
      'div',
      { class: 'import__scroll' },
      h(
        'table',
        { class: 'import__table import__counts' },
        h('caption', { class: 'import__caption' }, 'Counts per file'),
        h(
          'thead',
          {},
          h(
            'tr',
            {},
            h('th', { scope: 'col' }, 'File'),
            h('th', { scope: 'col', class: 'import__num' }, 'In the file'),
            h('th', { scope: 'col', class: 'import__num' }, 'Imported'),
            h('th', { scope: 'col', class: 'import__num' }, 'Difference'),
            h('th', { scope: 'col' }, 'Detail'),
          ),
        ),
        h(
          'tbody',
          {},
          ...counts.map((count) => {
            const differs = !isZero(count.difference);
            return h(
              'tr',
              { class: differs ? 'import__row--differs' : null },
              h('th', { scope: 'row' }, text(count.file)),
              h('td', { class: 'import__num' }, text(count.in_file)),
              h('td', { class: 'import__num' }, text(count.imported)),
              h(
                'td',
                { class: 'import__num' + (differs ? ' import__diff' : '') },
                text(count.difference),
                differs ? h('span', { class: 'import__sr' }, ' (differs)') : null,
              ),
              h('td', {}, text(count.detail)),
            );
          }),
          counts.length === 0 ? h('tr', {}, h('td', { colspan: '5', class: 'muted' }, 'No counts.')) : null,
        ),
      ),
    );
  }

  function drawDryRun() {
    drawDryRunForm();
    const tieout = state.tieout;
    if (!tieout) {
      dryRunResult.replaceChildren(
        state.dryRunIssues.length > 0 ? drawIssues(state.dryRunIssues, 'Dry run issues') : '',
      );
      return;
    }
    const banner = tieoutBanner(tieout);
    // The result banner sits directly above the tie-out table (per matter, then the firm totals).
    dryRunResult.replaceChildren(
      h(
        'div',
        { class: 'import__exports' },
        h('a', { class: 'button', href: tieoutHref(state.importId, 'csv'), download: '' }, 'Export CSV'),
        h('a', { class: 'button', href: tieoutHref(state.importId, 'pdf'), download: '' }, 'Export PDF'),
      ),
      h(
        'div',
        {
          class: 'import__banner import__result ' + (banner.ok ? 'import__banner--ok' : 'import__banner--bad'),
          role: 'status',
        },
        h('span', { class: 'import__banner-icon', 'aria-hidden': 'true' }, banner.ok ? '✓' : '✕'),
        h(
          'div',
          { class: 'import__banner-text' },
          h('strong', { class: 'import__banner-title' }, banner.title),
          h('span', {}, banner.detail),
        ),
      ),
      drawMatters(Array.isArray(tieout.rows) ? tieout.rows : []),
      drawTotals(tieout.totals ?? {}),
      drawCounts(Array.isArray(tieout.counts) ? tieout.counts : []),
      state.dryRunIssues.length > 0 ? drawIssues(state.dryRunIssues, 'Dry run issues') : '',
    );
  }

  // ---- Step 3: commit ----

  const commitBody = h('div', { class: 'import__commit' });
  step3.append(h('h2', { id: 'import-step-3' }, '3. Commit'), commitBody);

  async function runCommit() {
    const { confirmed } = await confirmDialog({
      title: 'Commit the import?',
      body: 'The Timeslips history is written to Aegis and the months up to the cutover are locked. This cannot be undone from this screen.',
      confirmLabel: 'Commit',
    });
    if (!confirmed || !alive) return;
    state.busy = 'commit';
    drawBusy();
    announce('Committing…');
    let result;
    try {
      const data = await ctx.api.post(BASE + '/imports/' + encodeURIComponent(state.importId) + '/commit', {});
      result = {
        status: text(data?.status),
        issues: Array.isArray(data?.issues) ? data.issues : [],
        error: '',
      };
      if (data?.tieout) state.tieout = data.tieout;
      if (result.status) state.status = result.status;
    } catch (error) {
      result = { status: 'FAILED', issues: [], error: messageOf(error) };
    }
    if (!alive) return;
    state.commitResult = result;
    state.busy = '';
    announce(result.status === 'COMMITTED' ? 'The import is committed.' : 'The commit failed.');
    drawAll();
  }

  function drawCommit() {
    const result = state.commitResult;
    const outcome = [];
    if (result) {
      if (result.status === 'COMMITTED') {
        outcome.push(h('div', { class: 'import__banner import__banner--ok', role: 'status' }, h('strong', {}, 'Committed'), h('span', {}, 'The Timeslips history is now in Aegis.')));
      } else {
        outcome.push(
          h(
            'div',
            { class: 'import__banner import__banner--bad', role: 'alert' },
            h('strong', {}, 'The commit failed'),
            h('span', {}, result.error || 'Nothing was written; see the issues below.'),
          ),
        );
      }
      if (result.issues.length > 0) outcome.push(drawIssues(result.issues, 'Commit issues'));
    }
    if (demo) {
      commitBody.replaceChildren(
        h('p', { class: 'import__demo-note' }, 'Demo edition: imports run as a preview and are rolled back'),
        ...outcome,
      );
      return;
    }
    const can = commitState({
      importId: state.importId,
      status: state.status,
      tieout: state.tieout,
      issues: state.issues,
      dryRunIssues: state.dryRunIssues,
    });
    const button = h(
      'button',
      {
        type: 'button',
        class: 'button button--primary',
        disabled: !can.enabled || Boolean(state.busy),
        'aria-describedby': can.reason ? 'import-commit-reason' : null,
        onclick: runCommit,
      },
      state.busy === 'commit' ? 'Committing…' : 'Commit the import',
    );
    commitBody.replaceChildren(
      h('p', { class: 'muted' }, 'Commit is available once the dry run ties out to the cent and there are no errors.'),
      h(
        'div',
        { class: 'import__actions' },
        button,
        can.reason ? h('span', { id: 'import-commit-reason', class: 'muted' }, can.reason) : null,
      ),
      ...outcome,
    );
  }

  function drawBusy() {
    drawUpload();
    drawDryRunForm();
    drawCommit();
  }

  function drawAll() {
    drawUpload();
    drawDryRun();
    drawCommit();
  }

  // ---- Load the unfinished or last import ----

  drawAll();
  try {
    const current = await ctx.api.get(BASE + '/imports/current');
    if (alive && current && typeof current === 'object' && importIdOf(current)) {
      resetAfterUpload(current);
      if (text(current.cutover)) state.cutover = text(current.cutover);
      state.tieout = current.tieout ?? null;
      if (Array.isArray(current.dry_run_issues)) state.dryRunIssues = current.dry_run_issues;
      drawAll();
    }
  } catch {
    // No earlier import to show; the screen starts at step 1.
  }

  return () => {
    alive = false;
  };
}
