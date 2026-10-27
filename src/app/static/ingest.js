'use strict';
/* global API, state, $, $$, esc, num, money, fmtBytes, api, dsFetch, isCancelled, errorMessage,
   loadDatasets, selectDataset, findDataset, activateTab, ensureBackgroundPoll */

// ══════════════════════════════════════════════════════════════════════
// Dataset ingestion modal: choose file → local preview → streamed upload with real
// progress → server inspection & explicit column mapping → background load with
// polling → validation results. Every value that comes from the uploaded file is
// rendered as text (textContent / esc), never as HTML.
// ══════════════════════════════════════════════════════════════════════

const PREVIEW_BYTES = 256 * 1024;
const PREVIEW_ROWS = 50;
const POLL_MS = 700;

const ingest = {
  file: null,
  xhr: null,
  datasetId: null,
  dataset: null,
  inspection: null,
  jobId: null,
  pollTimer: null,
  staging: false,
  lastFocus: null,
};

let examplesSeq = 0;

const STAGE_LABELS = {
  queued: 'Queued',
  parsing: 'Reading and parsing the CSV',
  validating: 'Validating keys, dates and numbers',
  cleaning: 'Applying cleaning rules',
  profiling: 'Profiling raw, validated and cleaned data',
  building_warehouse: 'Building the star schema',
  verifying: 'Verifying warehouse integrity',
  publishing: 'Publishing the new version',
};

// ── CSV preview parsing (browser side, first 256 KB only) ────────────

function parseCsvText(text, delimiter, maxRows) {
  const rows = [];
  let row = [];
  let field = '';
  let inQuotes = false;
  let i = 0;
  const n = text.length;
  while (i < n) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') { field += '"'; i += 2; continue; }
        inQuotes = false; i++; continue;
      }
      field += ch; i++; continue;
    }
    if (ch === '"' && field === '') { inQuotes = true; i++; continue; }
    if (ch === delimiter) { row.push(field); field = ''; i++; continue; }
    if (ch === '\r' || ch === '\n') {
      row.push(field); field = '';
      if (!(row.length === 1 && row[0] === '')) rows.push(row);
      row = [];
      if (ch === '\r' && text[i + 1] === '\n') i++;
      i++;
      if (rows.length >= maxRows) return { rows, reachedEnd: false };
      continue;
    }
    field += ch; i++;
  }
  if (field !== '' || row.length) { row.push(field); rows.push(row); }
  return { rows, reachedEnd: true };
}

function sniffDelimiterText(text) {
  let best = ',';
  let bestScore = -1;
  [',', ';', '\t', '|'].forEach((d, idx) => {
    const { rows } = parseCsvText(text, d, 30);
    if (!rows.length) return;
    const counts = rows.map(r => r.length);
    const freq = {};
    counts.forEach(c => { freq[c] = (freq[c] || 0) + 1; });
    const [mode, modeN] = Object.entries(freq).sort((a, b) => b[1] - a[1])[0];
    const score = Number(mode) > 1 ? modeN / counts.length + Number(mode) / 1000 - idx / 1e6 : 0;
    if (score > bestScore) { bestScore = score; best = d; }
  });
  return best;
}

const DELIM_LABEL = { ',': 'comma', ';': 'semicolon', '\t': 'tab', '|': 'pipe' };

function buildTable(table, header, rows) {
  table.textContent = '';
  const thead = document.createElement('thead');
  const htr = document.createElement('tr');
  header.forEach(h => {
    const th = document.createElement('th');
    th.scope = 'col';
    th.textContent = h;
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  const tbody = document.createElement('tbody');
  rows.forEach(r => {
    const tr = document.createElement('tr');
    r.forEach(cell => {
      const td = document.createElement('td');
      td.textContent = cell == null ? '' : String(cell);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(thead);
  table.appendChild(tbody);
}

async function readLocalPreview(file) {
  const wrap = $('#ingest-preview');
  const table = $('#ingest-preview-table');
  const meta = $('#ingest-preview-meta');
  if (!wrap || !table) return;
  try {
    const buf = await file.slice(0, PREVIEW_BYTES).arrayBuffer();
    let text = new TextDecoder('utf-8').decode(buf);
    if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1);
    const complete = file.size <= PREVIEW_BYTES;
    const delim = sniffDelimiterText(text);
    const parsed = parseCsvText(text, delim, PREVIEW_ROWS + 2);
    let rows = parsed.rows;
    if (!complete && parsed.reachedEnd && rows.length > 1) rows = rows.slice(0, -1); // cut by the slice
    if (!rows.length) { wrap.hidden = true; return; }
    const header = rows[0];
    const body = rows.slice(1, PREVIEW_ROWS + 1).map(r => header.map((_, i) => r[i] ?? ''));
    buildTable(table, header, body);
    if (meta) meta.textContent = `${DELIM_LABEL[delim] || 'comma'}-delimited · ${body.length} rows shown · ${header.length} columns`;
    wrap.hidden = false;
  } catch (err) {
    console.warn('Local preview failed:', err);
    wrap.hidden = true;
  }
}

// ── Modal plumbing ───────────────────────────────────────────────────

function ingestEl(id) { return document.getElementById(id); }

function showIngestError(message) {
  const el = ingestEl('ingest-error');
  if (!el) return;
  el.textContent = message;
  el.hidden = !message;
}

function showIngestStep(step) {
  $$('#ingest-modal .ingest-step').forEach(s => { s.hidden = s.dataset.step !== step; });
  const order = ['select', 'map', 'load', 'done'];
  $$('#ingest-modal .ingest-steps li').forEach(li => {
    const idx = order.indexOf(li.dataset.step);
    li.classList.toggle('active', li.dataset.step === step);
    li.classList.toggle('complete', idx < order.indexOf(step));
    if (li.dataset.step === step) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
  });
}

function resetIngest() {
  stopJobPolling();
  if (ingest.xhr) { ingest.xhr.abort(); ingest.xhr = null; }
  Object.assign(ingest, { file: null, datasetId: null, dataset: null, inspection: null, jobId: null });
  const input = ingestEl('ingest-file');
  if (input) input.value = '';
  ['ingest-file-info', 'ingest-preview', 'ingest-upload-progress'].forEach(id => { const el = ingestEl(id); if (el) el.hidden = true; });
  const up = ingestEl('ingest-upload-btn');
  if (up) { up.disabled = true; up.textContent = 'Upload & inspect'; }
  const cancel = ingestEl('ingest-upload-cancel');
  if (cancel) cancel.hidden = true;
  setBar('ingest-upload-bar', 'ingest-upload-bar-wrap', 0);
  showIngestError('');
  showIngestStep('select');
}

function trapFocus(e) {
  if (e.key !== 'Tab') return;
  const dialog = document.querySelector('#ingest-modal .ingest-dialog');
  const focusables = Array.from(dialog.querySelectorAll(
    'button:not([disabled]):not([hidden]), select:not([disabled]), input:not([disabled]):not([type="hidden"]), [tabindex]:not([tabindex="-1"])'
  )).filter(el => el.offsetParent !== null);
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (e.shiftKey && document.activeElement === first) { last.focus(); e.preventDefault(); }
  else if (!e.shiftKey && document.activeElement === last) { first.focus(); e.preventDefault(); }
}

function onIngestKeydown(e) {
  if (e.key === 'Escape') { e.preventDefault(); closeIngestModal(); }
  else trapFocus(e);
}

async function openIngestModal(opts = {}) {
  const modal = ingestEl('ingest-modal');
  if (!modal) return;
  // A sample copy is already in flight: another POST would register a duplicate dataset.
  if (opts.sampleId && ingest.staging) return;
  ingest.lastFocus = document.activeElement;
  resetIngest();
  modal.hidden = false;
  document.addEventListener('keydown', onIngestKeydown);
  const limit = state.config?.limits?.max_upload_bytes;
  const lim = ingestEl('ingest-limits');
  if (lim && limit) lim.textContent = `CSV (comma, semicolon, tab or pipe delimited) · up to ${fmtBytes(limit)}`;
  const sampleBtns = document.querySelectorAll('[data-action="load-sample"]');
  try {
    if (opts.sampleId) {
      ingest.staging = true;
      sampleBtns.forEach(b => { b.disabled = true; });
      showIngestStep('select');
      setUploadStatus('Copying the bundled sample and inspecting it…', 0.5);
      ingestEl('ingest-upload-progress').hidden = false;
      const res = await api(`${API}/datasets/samples/${encodeURIComponent(opts.sampleId)}`, { method: 'POST' });
      onInspection(res);
    } else if (opts.datasetId) {
      await resumeDataset(opts.datasetId);
    }
  } catch (err) {
    showIngestError(err.message);
  } finally {
    if (opts.sampleId) {
      ingest.staging = false;
      sampleBtns.forEach(b => { b.disabled = false; });
    }
  }
  setTimeout(() => {
    const first = modal.querySelector('.ingest-step:not([hidden]) button:not([disabled]), .ingest-step:not([hidden]) select');
    (first || ingestEl('ingest-close')).focus();
  }, 30);
}

function closeIngestModal() {
  if (ingest.xhr) {
    if (!confirm('An upload is in progress. Cancel it?')) return;
    ingest.xhr.abort();
    ingest.xhr = null;
  }
  const running = Boolean(ingest.pollTimer);
  stopJobPolling();
  const modal = ingestEl('ingest-modal');
  if (modal) modal.hidden = true;
  document.removeEventListener('keydown', onIngestKeydown);
  loadDatasets().then(() => { if (running) ensureBackgroundPoll(); });
  if (ingest.lastFocus && ingest.lastFocus.focus) ingest.lastFocus.focus();
}

async function resumeDataset(datasetId) {
  const detail = await api(`${API}/datasets/${encodeURIComponent(datasetId)}`);
  ingest.datasetId = datasetId;
  ingest.dataset = detail;
  const job = detail.job;
  if (detail.status === 'processing' && job && ['queued', 'running'].includes(job.status)) {
    ingest.jobId = job.job_id;
    showIngestStep('load');
    renderJob(job);
    startJobPolling();
    return;
  }
  if (detail.status === 'ready') {
    const audit = await api(`${API}/datasets/${encodeURIComponent(datasetId)}/audit`);
    renderIngestResult(audit);
    showIngestStep('done');
    return;
  }
  const res = await api(`${API}/datasets/${encodeURIComponent(datasetId)}/inspection`);
  onInspection(res);
  if (detail.status === 'failed' && detail.last_error) showIngestError(`The previous load failed: ${detail.last_error}`);
}

// ── Step 1: choose & upload ──────────────────────────────────────────

function acceptedExtension(name) {
  const exts = state.config?.accepted_extensions || ['.csv', '.txt', '.tsv'];
  return exts.some(ext => name.toLowerCase().endsWith(ext));
}

function pickIngestFile(file) {
  showIngestError('');
  if (!file) return;
  const limit = state.config?.limits?.max_upload_bytes;
  const problems = [];
  if (!acceptedExtension(file.name)) problems.push('Only .csv files (or .txt/.tsv delimited text) can be uploaded.');
  if (file.size === 0) problems.push('The selected file is empty.');
  if (limit && file.size > limit) problems.push(`The file is ${fmtBytes(file.size)}; the limit is ${fmtBytes(limit)}.`);
  const info = ingestEl('ingest-file-info');
  info.hidden = false;
  info.textContent = `${file.name} · ${fmtBytes(file.size)}`;
  const up = ingestEl('ingest-upload-btn');
  if (problems.length) {
    ingest.file = null;
    up.disabled = true;
    ingestEl('ingest-preview').hidden = true;
    showIngestError(problems.join(' '));
    return;
  }
  ingest.file = file;
  up.disabled = false;
  readLocalPreview(file);
}

function setBar(barId, wrapId, fraction) {
  const pct = Math.max(0, Math.min(100, Math.round(fraction * 100)));
  const bar = ingestEl(barId);
  const wrap = ingestEl(wrapId);
  if (bar) bar.style.width = `${pct}%`;
  if (wrap) wrap.setAttribute('aria-valuenow', String(pct));
  return pct;
}

function setUploadStatus(text, fraction) {
  const s = ingestEl('ingest-upload-status');
  if (s) s.textContent = text;
  if (fraction != null) {
    const pct = setBar('ingest-upload-bar', 'ingest-upload-bar-wrap', fraction);
    const p = ingestEl('ingest-upload-pct');
    if (p) p.textContent = `${pct}%`;
  }
}

function startUpload() {
  const file = ingest.file;
  if (!file || ingest.xhr) return;
  showIngestError('');
  const up = ingestEl('ingest-upload-btn');
  const cancel = ingestEl('ingest-upload-cancel');
  up.disabled = true;
  cancel.hidden = false;
  ingestEl('ingest-upload-progress').hidden = false;
  setUploadStatus('Uploading…', 0);

  const xhr = new XMLHttpRequest();
  ingest.xhr = xhr;
  xhr.open('POST', `${API}/datasets/uploads?filename=${encodeURIComponent(file.name)}`);
  xhr.setRequestHeader('Content-Type', 'text/csv');
  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) setUploadStatus(`Uploading… ${fmtBytes(e.loaded)} of ${fmtBytes(e.total)}`, e.loaded / e.total);
  };
  xhr.upload.onload = () => setUploadStatus('Upload complete. Inspecting the file on the server…', 1);
  xhr.onload = () => {
    ingest.xhr = null;
    cancel.hidden = true;
    let payload = {};
    try { payload = JSON.parse(xhr.responseText || '{}'); } catch (_) { payload = {}; }
    if (xhr.status === 201) {
      onInspection(payload);
    } else {
      up.disabled = false;
      setUploadStatus('Upload rejected.', 0);
      showIngestError(errorMessage(payload, xhr.status));
    }
  };
  xhr.onerror = () => {
    ingest.xhr = null;
    cancel.hidden = true;
    up.disabled = false;
    setUploadStatus('Upload failed.', 0);
    showIngestError('The upload failed because of a network error. Nothing was stored; try again.');
  };
  xhr.onabort = () => {
    ingest.xhr = null;
    cancel.hidden = true;
    up.disabled = false;
    setUploadStatus('Upload cancelled. Nothing was stored.', 0);
  };
  xhr.send(file);
}

function onInspection(payload) {
  ingest.dataset = payload.dataset;
  ingest.datasetId = payload.dataset.dataset_id;
  ingest.inspection = payload.inspection;
  const prog = ingestEl('ingest-upload-progress');
  if (prog) prog.hidden = true;
  renderMapping();
  showIngestStep('map');
  loadDatasets();
}

// ── Step 2: mapping review ───────────────────────────────────────────

function fillSelect(sel, options, selected) {
  sel.textContent = '';
  options.forEach(o => {
    const opt = document.createElement('option');
    opt.value = o.value;
    opt.textContent = o.label;
    if (o.value === selected) opt.selected = true;
    sel.appendChild(opt);
  });
}

function detectionBadge(detail) {
  const span = document.createElement('span');
  const status = detail?.status || 'unmapped';
  const map = {
    suggested: ['badge-green', 'Detected'],
    needs_confirmation: ['badge-amber', 'Please confirm'],
    ambiguous: ['badge-red', 'Ambiguous — choose'],
    unmapped: ['badge-slate', 'Not found'],
  };
  const [cls, text] = map[status] || map.unmapped;
  span.className = `badge ${cls}`;
  span.textContent = text;
  if (detail?.evidence) span.title = detail.evidence;
  if (detail?.options) span.title = `Candidates: ${detail.options.join(', ')}`;
  return span;
}

function columnExamples(name) {
  const col = (ingest.inspection?.columns || []).find(c => c.name === name);
  return col ? (col.examples || []).slice(0, 4).join(' · ') : '';
}

function renderMapping() {
  const ins = ingest.inspection;
  const cfg = state.config || {};
  if (!ins) return;
  showIngestError('');

  const summary = ingestEl('ingest-file-summary');
  summary.textContent = '';
  const items = [
    ['File', ingest.dataset?.original_filename],
    ['Size', fmtBytes(ins.file?.size_bytes)],
    ['Columns', num(ins.header?.count)],
    [ins.file?.sample_complete ? 'Rows' : 'Estimated rows', num(ins.sample?.estimated_total_rows)],
    ['Encoding', `${ins.encoding?.label}${ins.encoding?.has_bom ? ' (BOM)' : ''}`],
    ['Line endings', ins.line_endings?.style],
  ];
  items.forEach(([k, v]) => {
    const div = document.createElement('div');
    const b = document.createElement('span');
    b.className = 'ingest-k';
    b.textContent = k;
    const val = document.createElement('span');
    val.className = 'ingest-v';
    val.textContent = v ?? '—';
    div.append(b, val);
    summary.appendChild(div);
  });

  fillSelect(ingestEl('ingest-encoding'), (cfg.encodings || []), ins.encoding?.encoding);
  fillSelect(ingestEl('ingest-delimiter'), (cfg.delimiters || []), ins.delimiter?.value);
  fillSelect(ingestEl('ingest-decimal'), (cfg.decimal_separators || []), ins.decimal_separator?.value);

  const warn = ingestEl('ingest-warnings');
  warn.textContent = '';
  const messages = [
    ...(ins.warnings || []).map(w => w.message),
    ...(ins.mapping?.implausible_name_matches || []).map(w => w.message),
    ...(ins.mapping?.ambiguities || []).map(a => a.message),
  ];
  if (ins.decimal_separator?.suggested && !ins.decimal_separator?.explicit) {
    messages.push(`Numbers look like they use '${ins.decimal_separator.suggested}' as the decimal separator; it was applied. Change it above if that is wrong.`);
  }
  if (messages.length) {
    const ul = document.createElement('ul');
    ul.className = 'ingest-warning-list';
    messages.forEach(m => { const li = document.createElement('li'); li.textContent = m; ul.appendChild(li); });
    warn.appendChild(ul);
  }

  const columns = (ins.header?.columns || []).map(c => c.name);
  const tbody = document.querySelector('#ingest-mapping-table tbody');
  tbody.textContent = '';
  const roles = cfg.roles || [];
  const groups = [['core', 'Retail fields'], ['optional', 'Optional fields'], ['calendar_check', 'Supplied calendar columns (checked against the timestamp, never used as data)']];
  groups.forEach(([group, title]) => {
    const groupRoles = roles.filter(r => r.group === group);
    if (!groupRoles.length) return;
    const htr = document.createElement('tr');
    htr.className = 'ingest-group-row';
    const th = document.createElement('th');
    th.colSpan = 4;
    th.scope = 'colgroup';
    th.textContent = title;
    htr.appendChild(th);
    tbody.appendChild(htr);
    groupRoles.forEach(role => {
      const tr = document.createElement('tr');
      const name = document.createElement('td');
      const label = document.createElement('label');
      label.htmlFor = `map-${role.key}`;
      label.textContent = role.label;
      label.title = role.description;
      name.appendChild(label);
      if (role.required) {
        const req = document.createElement('span');
        req.className = 'badge badge-blue ingest-req';
        req.textContent = 'required';
        name.appendChild(req);
      }
      if (role.key === 'unit_price' || role.key === 'revenue') {
        const hint = document.createElement('span');
        hint.className = 'ingest-hint';
        hint.textContent = role.key === 'unit_price' ? 'unit price or line revenue required' : 'used when no unit price';
        name.appendChild(hint);
      }
      const selTd = document.createElement('td');
      const sel = document.createElement('select');
      sel.className = 'form-select ingest-map-select';
      sel.id = `map-${role.key}`;
      sel.dataset.role = role.key;
      fillSelect(sel, [{ value: '', label: '— not mapped —' }, ...columns.map(c => ({ value: c, label: c }))],
        ins.mapping?.suggested?.[role.key] || '');
      selTd.appendChild(sel);
      const det = document.createElement('td');
      det.appendChild(detectionBadge(ins.mapping?.details?.[role.key]));
      const ex = document.createElement('td');
      ex.className = 'ingest-examples';
      ex.textContent = columnExamples(sel.value);
      sel.addEventListener('change', () => {
        ex.textContent = columnExamples(sel.value);
        renderCapabilityPreview();
      });
      tr.append(name, selTd, det, ex);
      tbody.appendChild(tr);
    });
  });

  const df = ingestEl('ingest-date-format');
  const detection = ins.date_format || {};
  const dfOptions = (cfg.date_formats || []).map(f => ({ value: f.key, label: f.label }));
  if (!detection.group) dfOptions.unshift({ value: '', label: detection.ambiguous ? 'Choose: day-first or month-first?' : 'Choose a format…' });
  fillSelect(df, dfOptions, detection.group || '');
  const dfInfo = ingestEl('ingest-date-info');
  if (dfInfo) {
    const ratios = detection.success_ratio || {};
    dfInfo.textContent = detection.sample_size
      ? `Sample of ${num(detection.sample_size)} values parsed: ISO ${Math.round((ratios.iso || 0) * 100)}%, day-first ${Math.round((ratios.dmy || 0) * 100)}%, month-first ${Math.round((ratios.mdy || 0) * 100)}%.`
        + (detection.ambiguous ? ' Both readings are possible — please choose.' : '')
        + ((detection.unparsed_examples || []).length ? ` Unparsed examples: ${detection.unparsed_examples.slice(0, 3).join(', ')}.` : '')
      : 'No timestamp column detected yet.';
  }

  ingestEl('ingest-name').value = ingest.dataset?.display_name || '';
  const rulesList = ingestEl('ingest-rules-list');
  rulesList.textContent = '';
  (cfg.cleaning_rules || []).forEach(r => {
    const li = document.createElement('li');
    const b = document.createElement('strong');
    b.textContent = r.label;
    li.append(b, document.createTextNode(` — ${r.description}`));
    rulesList.appendChild(li);
  });
  renderCapabilityPreview();
}

function currentMapping() {
  const mapping = {};
  $$('#ingest-mapping-table .ingest-map-select').forEach(sel => { mapping[sel.dataset.role] = sel.value || null; });
  return mapping;
}

function capabilityPreview(m) {
  const req = (state.config?.roles || []).filter(r => r.required).map(r => r.key);
  const warehouse = req.every(r => m[r]) && Boolean(m.unit_price || m.revenue);
  const cal = (state.config?.roles || []).filter(r => r.group === 'calendar_check').some(r => m[r.key]);
  return [
    ['Warehouse load & OLAP cube', warehouse, 'needs invoice, product code, quantity, date and a unit price or revenue'],
    ['Geography breakdown', warehouse && Boolean(m.country), 'needs a country column'],
    ['Customer analytics, RFM & repeat-purchase ML', warehouse && Boolean(m.customer_id), 'needs a customer ID column'],
    ['Market basket analysis', warehouse, 'needs invoice and product code'],
    ['Product descriptions', warehouse && Boolean(m.description), 'needs a description column'],
    ['Supplied revenue reconciliation', warehouse && Boolean(m.revenue && m.unit_price), 'needs both unit price and a revenue column'],
    ['Calendar consistency checks', warehouse && cal, 'needs supplied year/month/... columns'],
  ];
}

function renderCapabilityPreview() {
  const el = ingestEl('ingest-capabilities');
  if (!el) return;
  el.textContent = '';
  const h = document.createElement('div');
  h.className = 'ingest-h3';
  h.textContent = 'With this mapping';
  el.appendChild(h);
  const ul = document.createElement('ul');
  capabilityPreview(currentMapping()).forEach(([label, ok, why]) => {
    const li = document.createElement('li');
    li.className = ok ? 'cap-on' : 'cap-off';
    li.textContent = `${ok ? '✓' : '✕'} ${label}${ok ? '' : ` — disabled (${why})`}`;
    ul.appendChild(li);
  });
  el.appendChild(ul);
}

function mappingProblems(mapping) {
  const problems = [];
  const roles = state.config?.roles || [];
  roles.filter(r => r.required && !mapping[r.key]).forEach(r => problems.push(`Map a column to "${r.label}".`));
  if (!mapping.unit_price && !mapping.revenue) problems.push('Map either "Unit price" or "Line revenue".');
  const used = {};
  Object.entries(mapping).forEach(([role, col]) => {
    if (!col) return;
    if (used[col]) problems.push(`Column "${col}" is mapped twice (${used[col]} and ${role}).`);
    used[col] = role;
  });
  if (!ingestEl('ingest-date-format').value) problems.push('Choose the timestamp format.');
  return problems;
}

async function reinspect() {
  if (!ingest.datasetId) return;
  showIngestError('');
  const btn = ingestEl('ingest-reinspect');
  btn.disabled = true;
  try {
    const res = await api(`${API}/datasets/${encodeURIComponent(ingest.datasetId)}/inspection`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        encoding: ingestEl('ingest-encoding').value || null,
        delimiter: ingestEl('ingest-delimiter').value || null,
        decimal_separator: ingestEl('ingest-decimal').value || null,
      }),
    });
    ingest.inspection = res.inspection;
    ingest.dataset = res.dataset;
    renderMapping();
  } catch (err) {
    showIngestError(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function startIngest() {
  const mapping = currentMapping();
  const problems = mappingProblems(mapping);
  if (problems.length) { showIngestError(problems.join(' ')); return; }
  showIngestError('');
  const btn = ingestEl('ingest-start');
  btn.disabled = true;
  try {
    const job = await api(`${API}/datasets/${encodeURIComponent(ingest.datasetId)}/ingest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        mapping,
        date_format: ingestEl('ingest-date-format').value || null,
        apply_cleaning: ingestEl('ingest-apply-cleaning').checked,
        exclude_service_codes: ingestEl('ingest-exclude-service').checked,
        display_name: ingestEl('ingest-name').value.trim() || null,
        encoding: ingestEl('ingest-encoding').value || null,
        delimiter: ingestEl('ingest-delimiter').value || null,
        decimal_separator: ingestEl('ingest-decimal').value || null,
      }),
    });
    ingest.jobId = job.job_id;
    showIngestStep('load');
    renderJob(job);
    startJobPolling();
    loadDatasets();
  } catch (err) {
    showIngestError(err.message);
  } finally {
    btn.disabled = false;
  }
}

async function discardUpload() {
  if (!ingest.datasetId) return;
  const name = ingest.dataset?.display_name || 'this upload';
  // A ready dataset loses its published warehouse and audit too, not just the file.
  const what = ingest.dataset?.selectable
    ? 'This permanently deletes the uploaded file, its warehouse and its data-quality audit.'
    : 'The uploaded file is deleted from the server.';
  if (!confirm(`Discard "${name}"? ${what}`)) return;
  try {
    await api(`${API}/datasets/${encodeURIComponent(ingest.datasetId)}`, { method: 'DELETE' });
    if (state.datasetId === ingest.datasetId) clearSelection('Dataset deleted');
    resetIngest();
    await loadDatasets();
  } catch (err) {
    showIngestError(err.message);
  }
}

// ── Step 3: job progress ─────────────────────────────────────────────

function stopJobPolling() {
  if (ingest.pollTimer) clearTimeout(ingest.pollTimer);
  ingest.pollTimer = null;
}

function startJobPolling() {
  stopJobPolling();
  const tick = async () => {
    if (!ingest.jobId) return;
    // stopJobPolling()/startJobPolling() replace pollTimer; a tick resolving after that must not re-arm.
    const myTimer = ingest.pollTimer;
    try {
      const job = await api(`${API}/jobs/${encodeURIComponent(ingest.jobId)}`);
      if (ingest.pollTimer !== myTimer) return;
      renderJob(job);
      if (['succeeded', 'failed', 'cancelled'].includes(job.status)) {
        ingest.pollTimer = null;
        await handleJobFinished(job);
        return;
      }
    } catch (err) {
      if (ingest.pollTimer !== myTimer) return;
      showIngestError(`Could not read job status: ${err.message}`);
      // 4xx (e.g. job or dataset deleted) will not fix itself; stop instead of retrying forever.
      if (err.status >= 400 && err.status < 500) { stopJobPolling(); return; }
    }
    ingest.pollTimer = setTimeout(tick, POLL_MS);
  };
  ingest.pollTimer = setTimeout(tick, POLL_MS);
}

function renderJob(job) {
  const list = ingestEl('ingest-stage-list');
  const stages = (job.stages || []).filter(s => s !== 'queued');
  const current = job.stage;
  const currentIdx = stages.indexOf(current);
  list.textContent = '';
  stages.forEach((s, idx) => {
    const li = document.createElement('li');
    const done = job.status === 'succeeded' || (currentIdx >= 0 && idx < currentIdx);
    li.className = done ? 'done' : (s === current ? 'current' : 'pending');
    li.textContent = `${done ? '✓' : (s === current ? '…' : '○')} ${STAGE_LABELS[s] || s}`;
    list.appendChild(li);
  });
  const p = job.progress || {};
  const pct = setBar('ingest-job-bar', 'ingest-job-bar-wrap', p.fraction || 0);
  ingestEl('ingest-job-pct').textContent = `${pct}%`;
  let text = STAGE_LABELS[current] || current || job.status;
  if (current === 'parsing' && p.bytes_total) text += ` — ${fmtBytes(p.bytes_read)} of ${fmtBytes(p.bytes_total)}, ${num(p.rows_read)} records`;
  if (job.status === 'queued') text = 'Waiting for a free worker…';
  ingestEl('ingest-job-status').textContent = text;
  ingestEl('ingest-job-cancel').disabled = !['queued', 'running'].includes(job.status);
}

async function cancelJob() {
  if (!ingest.jobId) return;
  if (!confirm('Cancel this load? Any partially built warehouse is discarded.')) return;
  try {
    await api(`${API}/jobs/${encodeURIComponent(ingest.jobId)}/cancel`, { method: 'POST' });
  } catch (err) {
    showIngestError(err.message);
  }
}

async function handleJobFinished(job) {
  await loadDatasets();
  // Audit the job's own version: after a failed reload the dataset's current version is the old published one.
  const vq = job.version != null ? `?version=${encodeURIComponent(job.version)}` : '';
  if (job.status === 'succeeded') {
    try {
      const audit = await api(`${API}/datasets/${encodeURIComponent(job.dataset_id)}/audit${vq}`);
      renderIngestResult(audit);
      showIngestStep('done');
    } catch (err) {
      showIngestError(err.message);
    }
    return;
  }
  if (job.status === 'cancelled') {
    showIngestError('The load was cancelled. Nothing was published; you can adjust the mapping and try again.');
  } else {
    showIngestError(job.error || 'The load failed.');
    try {
      const audit = await api(`${API}/datasets/${encodeURIComponent(job.dataset_id)}/audit${vq}`);
      renderIngestResult(audit);
      showIngestStep('done');
      return;
    } catch (_) { /* no audit for this failure */ }
  }
  try {
    const res = await api(`${API}/datasets/${encodeURIComponent(job.dataset_id)}/inspection`);
    onInspection(res);
  } catch (err) {
    showIngestError(err.message);
  }
}

// ── Step 4: results ──────────────────────────────────────────────────

function renderIngestResult(audit) {
  const el = ingestEl('ingest-result');
  const m = audit.manifest || {};
  const c = m.counts || {};
  const published = audit.published;
  ingest.datasetId = audit.dataset.dataset_id;
  ingest.dataset = audit.dataset;
  const rejections = (m.rejections || []).slice(0, 5);
  const warnings = (m.warnings || []).filter(w => w.count > 0).slice(0, 6);
  const passed = (m.verification || []).filter(v => v.passed).length;
  const total = (m.verification || []).length;
  el.innerHTML = `
    <div class="ingest-result-head ${published ? 'ok' : 'fail'}">
      <strong>${published ? 'Loaded and verified' : 'Not loaded'}</strong>
      <span>${esc(audit.dataset.display_name)} · version ${esc(audit.version)}</span>
    </div>
    ${audit.version_error ? `<p class="ingest-error-text">${esc(audit.version_error)}</p>` : ''}
    <div class="ingest-kpis">
      <div><span>Records read</span><strong>${num(c.records_read)}</strong></div>
      <div><span>Loaded</span><strong>${num(c.rows_loaded)}</strong></div>
      <div><span>Rejected</span><strong>${num(c.rows_rejected)}</strong></div>
      <div><span>Excluded by cleaning</span><strong>${num(c.rows_excluded)}</strong></div>
      <div><span>Retention</span><strong>${c.retention_rate_pct != null ? esc(c.retention_rate_pct.toFixed(2)) + '%' : '—'}</strong></div>
    </div>
    <p class="ingest-help">${c.reconciles ? 'Every record is accounted for exactly once (read = rejected + excluded + loaded).' : ''}
      ${total ? ` Warehouse verification: ${passed} of ${total} checks passed.` : ''}
      Cleaning rules ${m.cleaning?.applied ? 'were applied' : 'were not applied'}.</p>
    ${rejections.length ? `<h4 class="ingest-h4">Rejected records (each counted once)</h4><ul class="ingest-list">${rejections.map(r => `<li>${esc(r.label)}: <strong>${num(r.count)}</strong></li>`).join('')}</ul>` : ''}
    ${warnings.length ? `<h4 class="ingest-h4">Quality warnings on loaded data (may overlap)</h4><ul class="ingest-list">${warnings.map(w => `<li>${esc(w.label)}: <strong>${num(w.count)}</strong></li>`).join('')}</ul>` : ''}
  `;
  const use = ingestEl('ingest-use');
  if (use) use.disabled = !published;
  const openAudit = ingestEl('ingest-open-audit');
  if (openAudit) openAudit.disabled = !published;
}

async function useIngestedDataset(openAudit) {
  const id = ingest.datasetId;
  closeIngestModal();
  await loadDatasets();
  if (findDataset(id)?.selectable) {
    await selectDataset(id);
    if (openAudit) activateTab('pane-audit');
  }
}

async function backToMapping() {
  if (!ingest.datasetId) return;
  try {
    const res = await api(`${API}/datasets/${encodeURIComponent(ingest.datasetId)}/inspection`);
    onInspection(res);
  } catch (err) {
    showIngestError(err.message);
  }
}

function initIngestModal() {
  const modal = ingestEl('ingest-modal');
  if (!modal) return;
  ingestEl('ingest-close').addEventListener('click', closeIngestModal);
  modal.addEventListener('click', (e) => { if (e.target === modal) closeIngestModal(); });

  const zone = ingestEl('ingest-dropzone');
  const input = ingestEl('ingest-file');
  zone.addEventListener('click', () => input.click());
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('dragover'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.classList.remove('dragover');
    if (e.dataTransfer.files.length > 1) showIngestError('Drop one file at a time.');
    pickIngestFile(e.dataTransfer.files[0]);
  });
  input.addEventListener('change', () => pickIngestFile(input.files[0]));

  ingestEl('ingest-upload-btn').addEventListener('click', startUpload);
  ingestEl('ingest-upload-cancel').addEventListener('click', () => { if (ingest.xhr) ingest.xhr.abort(); });
  ingestEl('ingest-reinspect').addEventListener('click', reinspect);
  ingestEl('ingest-start').addEventListener('click', startIngest);
  ingestEl('ingest-discard').addEventListener('click', discardUpload);
  ingestEl('ingest-job-cancel').addEventListener('click', cancelJob);
  ingestEl('ingest-back').addEventListener('click', backToMapping);
  ingestEl('ingest-use').addEventListener('click', () => useIngestedDataset(false));
  ingestEl('ingest-open-audit').addEventListener('click', () => useIngestedDataset(true));
}

// ══════════════════════════════════════════════════════════════════════
// Data-quality audit tab: renders only what the backend recorded for the selected
// dataset version (manifest). Raw / validated / cleaned / warehouse stages are
// shown side by side with their definitions.
// ══════════════════════════════════════════════════════════════════════

const STAGE_METRICS = [
  ['rows', 'Records', 'Records in this stage.'],
  ['column_count', 'Columns', 'Raw: columns in the file. Validated/cleaned: mapped canonical fields. Warehouse: fact_sales columns.'],
  ['total_null_values', 'Missing values', 'Raw: empty or null-token cells across all columns. Later stages: missing values in mapped fields.'],
  ['exact_duplicate_records', 'Exact duplicate records', 'Records whose every source field equals an earlier record (raw only).'],
  ['duplicate_lines', 'Duplicate lines', 'Records identical to an earlier one on every mapped canonical field.'],
  ['invalid_dates', 'Invalid timestamps', 'Non-empty invoice dates that could not be parsed with the chosen format.'],
  ['invalid_quantity', 'Invalid quantities', 'Non-empty quantities that are not numbers.'],
  ['invalid_unit_price', 'Invalid unit prices', 'Non-empty unit prices that are not numbers.'],
  ['cancellations', 'Cancellation invoices', "Invoice numbers starting with 'C'."],
  ['non_positive_quantity', 'Quantity ≤ 0', 'Zero or negative quantities.'],
  ['non_positive_unit_price', 'Unit price ≤ 0', 'Zero or negative unit prices.'],
  ['missing_customer_id', 'Missing customer ID', 'Lines without a customer identifier.'],
  ['unique_invoices', 'Unique invoices', 'Raw: distinct values as written. Later stages: after trimming/normalisation.'],
  ['unique_products', 'Unique products', 'Distinct stock codes.'],
  ['unique_customers', 'Unique customers', 'Raw counts "12345.0" and "12345" separately; later stages after normalisation.'],
  ['unique_countries', 'Unique countries', 'Distinct country values.'],
  ['date_range', 'Date range', 'First and last parsed timestamp.'],
  ['total_quantity', 'Total quantity', 'Sum of quantity (not computed for unvalidated raw records).'],
  ['total_revenue', 'Total line revenue', 'Exact decimal sum of line revenue (not computed for raw records).'],
];

function auditVal(profile, key) {
  if (!profile) return '—';
  if (key === 'date_range') {
    if (!profile.date_min) return '—';
    return `${String(profile.date_min).replace('T', ' ')} → ${String(profile.date_max).replace('T', ' ')}`;
  }
  const v = profile[key];
  if (v === null || v === undefined) return '—';
  if (key === 'total_revenue') return money(v);
  if (key === 'total_quantity') return num(v);
  return num(v);
}

function renderAuditEmpty(message) {
  const empty = $('#audit-empty');
  const content = $('#audit-content');
  if (empty) { empty.hidden = false; const p = $('#audit-empty-text'); if (p) p.textContent = message; }
  if (content) content.hidden = true;
  const name = $('#audit-dataset-name');
  if (name) name.textContent = 'No dataset selected';
  const badge = $('#audit-badge');
  if (badge) { badge.className = 'badge badge-slate'; badge.textContent = 'No audit'; }
}

function renderAuditLoading() {
  const name = $('#audit-dataset-name');
  if (name) name.textContent = 'Loading audit…';
}

async function loadAudit() {
  if (!state.datasetId) { renderAuditEmpty('Select or upload a dataset to see its data-quality audit.'); return; }
  try {
    const res = await dsFetch(`${API}/datasets/${encodeURIComponent(state.datasetId)}/audit`);
    renderAudit(res);
  } catch (err) {
    if (isCancelled(err)) return;
    renderAuditEmpty(`The audit could not be loaded: ${err.message}`);
  }
}

function cellsRow(tr, values) {
  values.forEach(v => {
    const td = document.createElement('td');
    if (v instanceof Node) td.appendChild(v); else td.textContent = v == null ? '—' : String(v);
    tr.appendChild(td);
  });
}

function fillTbody(id, rows, emptyText, span) {
  const tb = document.getElementById(id);
  if (!tb) return;
  tb.textContent = '';
  if (!rows.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = span;
    td.className = 'center placeholder';
    td.textContent = emptyText;
    tr.appendChild(td);
    tb.appendChild(tr);
    return;
  }
  rows.forEach(values => {
    const tr = document.createElement('tr');
    cellsRow(tr, values);
    tb.appendChild(tr);
  });
}

function examplesButton(kind, code) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn btn-outline btn-sm';
  b.textContent = 'Examples';
  b.dataset.examplesKind = kind;
  b.dataset.examplesCode = code;
  return b;
}

function badgeNode(text, cls) {
  const s = document.createElement('span');
  s.className = `badge ${cls}`;
  s.textContent = text;
  return s;
}

function renderAudit(res) {
  const m = res.manifest || {};
  const c = m.counts || {};
  const src = m.source || {};
  const empty = $('#audit-empty');
  const content = $('#audit-content');
  if (empty) empty.hidden = true;
  if (content) content.hidden = false;

  $('#audit-dataset-name').textContent = `${res.dataset.display_name} · version ${res.version}`;
  const badge = $('#audit-badge');
  badge.className = `badge ${res.published ? 'badge-green' : 'badge-red'}`;
  badge.textContent = res.published ? 'Published & verified' : `Version ${res.version_status}`;
  const err = $('#audit-version-error');
  if (err) { err.hidden = !res.version_error; err.textContent = res.version_error || ''; }

  const kpi = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  kpi('audit-kpi-raw', num(c.records_read));
  kpi('audit-kpi-clean', num(c.rows_loaded));
  kpi('audit-kpi-rejected', num(c.rows_rejected));
  kpi('audit-kpi-removed', num(c.rows_excluded));
  kpi('audit-kpi-retention', c.retention_rate_pct != null ? `${c.retention_rate_pct.toFixed(2)}%` : '—');
  const recon = $('#audit-reconcile');
  if (recon) {
    recon.textContent = `${num(c.records_read)} read = ${num(c.rows_rejected)} rejected + ${num(c.rows_excluded)} excluded + ${num(c.rows_loaded)} loaded`
      + (c.reconciles ? ' ✓' : ' — does not reconcile');
    recon.className = c.reconciles ? 'audit-reconcile ok' : 'audit-reconcile fail';
  }

  const cfg = m.config || {};
  fillTbody('tbody-audit-source', [
    ['Original file', res.dataset.original_filename],
    ['Size', fmtBytes(src.size_bytes)],
    ['SHA-256', (src.sha256 || '').slice(0, 16) + '…'],
    ['Encoding', `${src.encoding_label || src.encoding}${src.blank_lines_skipped != null ? '' : ''}`],
    ['Delimiter / decimal separator', `${src.delimiter_label || ''} / '${src.decimal_separator || '.'}'`],
    ['Timestamp format group', src.date_format_group],
    ['Blank lines skipped', num(src.blank_lines_skipped)],
    ['Records with trailing empty fields removed', num(src.trailing_empty_fields_trimmed)],
    ['NUL bytes found', num(src.nul_bytes_replaced)],
    ['Cleaning rules applied', m.cleaning?.applied ? 'Yes' : 'No'],
    ['Service codes excluded', m.cleaning?.exclude_service_codes ? 'Yes' : 'No'],
    ['Loaded at', String(m.built_at || '').replace('T', ' ')],
    ['Pipeline / schema version', `${m.pipeline_version || '—'} / ${m.schema_version || '—'}`],
    ['Mapped roles', cfg.pipeline_version ? `${Object.keys(cfg.mapping_by_name || {}).filter(k => cfg.mapping_by_name[k]).length} mapped roles` : '—'],
  ], 'No source information recorded.', 2);

  const p = m.profiles || {};
  fillTbody('tbody-audit-stages', STAGE_METRICS.map(([key, label, def]) => {
    const l = document.createElement('span');
    l.textContent = label;
    l.title = def;
    l.className = 'audit-metric';
    return [l, auditVal(p.raw, key), auditVal(p.validated, key), auditVal(p.cleaned, key), auditVal(p.warehouse, key)];
  }), 'No profiles recorded.', 5);

  const defs = $('#audit-definitions');
  if (defs) {
    defs.textContent = '';
    Object.entries(res.stage_definitions || {}).forEach(([k, v]) => {
      const dt = document.createElement('dt');
      dt.textContent = k.charAt(0).toUpperCase() + k.slice(1);
      const dd = document.createElement('dd');
      dd.textContent = v;
      defs.append(dt, dd);
    });
  }

  const checks = m.rejection_checks || {};
  fillTbody('tbody-audit-rejections', (m.rejections || []).map(r => [
    r.label, num(r.count), checks[r.code] != null ? num(checks[r.code]) : '—', r.description, examplesButton('rejected', r.code),
  ]), 'No records were rejected.', 5);

  const accepted = c.rows_validated || 0;
  fillTbody('tbody-audit-warnings', (m.warnings || []).map(w => [
    w.label, num(w.count), accepted ? `${(100 * w.count / accepted).toFixed(2)}%` : '—', w.description,
    w.count && w.code !== 'calendar_mismatch' ? examplesButton('warning', w.code) : '',
  ]), 'No quality warnings.', 5);

  const cleaning = m.cleaning || {};
  const rules = cleaning.applied ? cleaning.rules : (cleaning.preview_if_applied || cleaning.rules || []);
  const cleanTitle = $('#audit-cleaning-title');
  if (cleanTitle) cleanTitle.textContent = cleaning.applied
    ? 'Cleaning rules (applied, in order)'
    : 'Cleaning rules — NOT applied (preview of what they would remove)';
  fillTbody('tbody-audit-cleaning', (rules || []).map(r => [
    r.label,
    !r.applicable ? badgeNode('n/a', 'badge-slate') : (cleaning.applied && r.enabled ? badgeNode('applied', 'badge-green') : badgeNode(cleaning.applied ? 'off' : 'preview', 'badge-amber')),
    num(r.rows_before), num(r.rows_removed), num(r.rows_after), r.note || r.description,
    cleaning.applied && r.enabled && r.rows_removed ? examplesButton('excluded', r.code) : '',
  ]), 'No cleaning information recorded.', 7);

  fillTbody('tbody-audit-steps', (m.transformations || []).map(s => [
    `#${s.step}`, s.label, num(s.rows_in), s.rows_removed ? `−${num(s.rows_removed)}` : '0', num(s.rows_out),
    s.values_changed != null ? num(s.values_changed) : '—', s.detail,
  ]), 'No transformations recorded.', 7);
  const stepsBadge = $('#audit-steps-badge');
  if (stepsBadge) stepsBadge.textContent = `${(m.transformations || []).length} recorded steps`;

  fillTbody('tbody-audit-columns', (m.columns || []).map(col => [
    num(col.index + 1), col.name, col.role_label || '—', col.usage, num(col.raw_nulls), num(col.raw_distinct),
  ]), 'No column information.', 6);

  const cal = (m.calendar_checks || []).map(ch => [
    ch.label, ch.column, num(ch.rows_compared), num(ch.mismatches), num(ch.unparseable), ch.convention || '—',
    (ch.examples || []).slice(0, 2).map(e => `line ${e.line}: ${e.supplied} vs ${e.parsed_timestamp}`).join('; ') || '—',
  ]);
  fillTbody('tbody-audit-calendar', cal, 'No supplied calendar columns were mapped.', 7);

  const rc = m.revenue_check;
  const revEl = $('#audit-revenue-check');
  if (revEl) {
    revEl.textContent = rc
      ? `Supplied column "${rc.supplied_column}": ${num(rc.rows_compared)} rows compared, ${num(rc.mismatches)} differ by more than ${rc.tolerance}, `
        + `${num(rc.unparseable)} not numeric. Sum supplied ${money(rc.sum_supplied)} vs computed ${money(rc.sum_computed)} `
        + `(max difference ${rc.max_abs_difference ?? '—'}). Line revenue used: ${rc.revenue_used}.`
      : 'No supplied revenue column was compared with quantity × unit price.';
  }

  fillTbody('tbody-audit-verification', (m.verification || []).map(v => [
    v.check.replace(/_/g, ' '), badgeNode(v.passed ? 'passed' : 'FAILED', v.passed ? 'badge-green' : 'badge-red'), v.detail,
  ]), res.published ? 'No verification recorded.' : 'Verification did not run because the load stopped earlier.', 3);

  const caps = $('#audit-capabilities');
  if (caps) {
    caps.textContent = '';
    Object.values(m.capabilities || {}).forEach(cap => {
      const li = document.createElement('li');
      li.className = cap.enabled ? 'cap-on' : 'cap-off';
      li.textContent = `${cap.enabled ? '✓' : '✕'} ${cap.label}${cap.reason ? ` — ${cap.reason}` : ''}`;
      caps.appendChild(li);
    });
  }
  const wh = m.warehouse || {};
  const whEl = $('#audit-warehouse');
  if (whEl) {
    const t = wh.tables || {};
    whEl.textContent = wh.tables
      ? `fact_sales ${num(t.fact_sales)} rows · dim_date ${num(t.dim_date)} days (${num(wh.calendar_days_with_sales)} with sales) · `
        + `dim_product ${num(t.dim_product)} · dim_customer ${num(t.dim_customer)} · dim_geography ${num(t.dim_geography)}. `
        + `${wh.grain || ''} Unknown customer member used: ${wh.unknown_customer_member_used ? `yes (${num(wh.facts_with_unknown_customer)} lines)` : 'no'}. `
        + `Unknown geography member used: ${wh.unknown_geography_member_used ? `yes (${num(wh.facts_with_unknown_geography)} lines)` : 'no'}. `
        + `${wh.description_rule || ''}`
      : 'No warehouse was published for this version.';
  }
  const ex = $('#audit-examples');
  if (ex) ex.hidden = true;
}

async function showAuditExamples(kind, code) {
  const box = $('#audit-examples');
  const table = $('#audit-examples-table');
  const title = $('#audit-examples-title');
  if (!box || !state.datasetId) return;
  const my = ++examplesSeq;
  box.hidden = false;
  title.textContent = `Loading examples for ${code}…`;
  table.textContent = '';
  try {
    const res = await dsFetch(`${API}/datasets/${encodeURIComponent(state.datasetId)}/issues?${new URLSearchParams({ kind, code, limit: 20 })}`);
    if (my !== examplesSeq) return;
    title.textContent = `${kind === 'rejected' ? 'Rejected' : kind === 'excluded' ? 'Excluded' : 'Flagged'} records — ${code} (raw values as uploaded, up to 20)`;
    const header = ['Line', ...(res.columns || [])];
    const rows = (res.samples || []).map(s => [s.line_no, ...(s.values || [])]);
    if (!rows.length) { title.textContent = `No stored examples for ${code}.`; return; }
    buildTable(table, header, rows);
    box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (err) {
    if (isCancelled(err) || my !== examplesSeq) return;
    title.textContent = `Examples could not be loaded: ${err.message}`;
  }
}

function initAudit() {
  const pane = document.getElementById('pane-audit');
  if (!pane) return;
  pane.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-examples-kind]');
    if (btn) showAuditExamples(btn.dataset.examplesKind, btn.dataset.examplesCode);
  });
  const closeEx = $('#audit-examples-close');
  if (closeEx) closeEx.addEventListener('click', () => { $('#audit-examples').hidden = true; });
}
