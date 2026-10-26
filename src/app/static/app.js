/**
 * Smart Retail Intelligence Engine — Dashboard Application
 * Modular, clean JavaScript for Phases 1-5 analytics dashboard.
 *
 * Modules:
 *  1. App       – init, state, helpers
 *  2. Datasets  – registry listing, switching, upload
 *  3. EDA       – Overview KPIs, trends, products, geography, seasonality, customer distribution
 *  4. RFM       – Customer segmentation (K-Means)
 *  5. ML        – Repeat purchase prediction
 *  6. Basket    – Apriori market basket analysis
 */

'use strict';

const API = '/api';
const SELECTED_DATASET_KEY = 'sri.selectedDatasetId';

// ── State ────────────────────────────────────────────────────────────
// The selected dataset lives in the browser (localStorage) and is sent explicitly with
// every request. The server has no implicit "active" dataset and never falls back to a
// bundled benchmark.
const state = {
  datasetId: null,
  datasets: [],
  config: null,
  samples: [],
  generation: 0,          // bumps on every dataset switch; stale responses are ignored
  abort: null,            // AbortController for dataset-dependent requests
};

// ── Helpers ──────────────────────────────────────────────────────────
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

function esc(s) {
  if (s === null || s === undefined) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function money(v) {
  if (v == null || isNaN(v)) return '—';
  return '£' + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function num(v) { return v != null && v !== '' && !isNaN(v) ? Number(v).toLocaleString() : '—'; }

function fmtBytes(n) {
  if (n == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  let v = Number(n), i = 0;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(i ? 1 : 0)} ${units[i]}`;
}

class ApiError extends Error {
  constructor(message, status, code, payload) {
    super(message);
    this.status = status;
    this.code = code;
    this.payload = payload || {};
  }
}

class StaleResponse extends Error {}

function errorMessage(payload, status) {
  const d = payload && payload.detail;
  if (typeof d === 'string') return payload.hint ? `${d} ${payload.hint}` : d;
  if (Array.isArray(d)) {
    return d.map(e => `${(e.loc || []).slice(1).join('.') || 'request'}: ${e.msg}`).join('; ');
  }
  return `Request failed (HTTP ${status})`;
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const payload = await res.json().catch(() => ({}));
    throw new ApiError(errorMessage(payload, res.status), res.status, payload.code, payload);
  }
  if (res.status === 204) return {};
  return res.json();
}

// Dataset-dependent request: aborted on dataset switch and rejected if it resolves late.
async function dsFetch(url, opts = {}) {
  const gen = state.generation;
  const res = await api(url, { ...opts, signal: state.abort ? state.abort.signal : undefined });
  if (gen !== state.generation) throw new StaleResponse('stale');
  return res;
}

function isCancelled(err) {
  return err instanceof StaleResponse || (err && err.name === 'AbortError');
}

function q(params) {
  const p = { ...(params || {}) };
  if (state.datasetId) p.dataset_id = state.datasetId;
  const s = new URLSearchParams(p).toString();
  return s ? '?' + s : '';
}

// ── Tab System ───────────────────────────────────────────────────────
function activateTab(paneId) {
  $$('.tab-btn').forEach(b => {
    const on = b.dataset.tab === paneId;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  $$('.tab-pane').forEach(p => p.classList.toggle('active', p.id === paneId));
  if (paneId === 'pane-olap') onOlapTabActive(); else stopOlapAnimation();
}

function initTabs() {
  $$('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => activateTab(btn.dataset.tab));
  });
}

function onOlapTabActive() {
  if (!olapInitialized) return;
  handleResize();
  startAnimationLoop();
}

function stopOlapAnimation() {
  if (olapAnimId) cancelAnimationFrame(olapAnimId);
  olapAnimId = null;
  olapIsAnimating = false;
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Datasets (registry, selection, deletion)
// ══════════════════════════════════════════════════════════════════════

function datasetLabel(d) {
  const rows = d.summary && d.summary.rows_loaded != null ? ` — ${num(d.summary.rows_loaded)} rows` : '';
  const pending = {
    uploaded: ' (uploaded — finish mapping)',
    processing: ' (loading…)',
    failed: ' (load failed — review)',
  }[d.status] || '';
  return `${d.display_name}${d.selectable ? rows : ''}${d.selectable && d.status === 'processing' ? ' (reloading…)' : (d.selectable ? '' : pending)}`;
}

async function loadDatasets() {
  const sel = $('#dataset-select');
  try {
    const json = await api(`${API}/datasets`);
    state.datasets = json.datasets || [];
  } catch (err) {
    console.error('loadDatasets error:', err);
    state.datasets = [];
    setStatus('Dataset registry unavailable');
  }
  if (!sel) return state.datasets;
  sel.innerHTML = '';
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = state.datasets.length ? 'Select a dataset…' : 'No datasets yet';
  sel.appendChild(placeholder);
  state.datasets.forEach(d => {
    const opt = document.createElement('option');
    opt.value = d.dataset_id;
    opt.textContent = datasetLabel(d);
    if (d.dataset_id === state.datasetId) opt.selected = true;
    sel.appendChild(opt);
  });
  if (!state.datasetId) placeholder.selected = true;
  const del = $('#btn-remove-dataset');
  if (del) del.disabled = !state.datasets.length;
  return state.datasets;
}

function findDataset(id) {
  return state.datasets.find(d => d.dataset_id === id) || null;
}

function setStatus(text) {
  const el = $('#status-text');
  if (el) el.textContent = text || 'No dataset selected';
}

function setDatasetDependentVisibility(hasDataset) {
  const banner = $('#no-dataset-banner');
  if (banner) banner.hidden = hasDataset;
  $$('.requires-dataset').forEach(el => { el.hidden = !hasDataset; });
  const olapEmpty = $('#olap-empty-state');
  const olapWorkspace = $('#olap-workspace');
  if (olapEmpty) olapEmpty.style.display = hasDataset ? 'none' : 'block';
  if (olapWorkspace) olapWorkspace.style.display = hasDataset ? 'block' : 'none';
}

function resetDatasetRequests() {
  state.generation += 1;
  if (state.abort) state.abort.abort();
  state.abort = new AbortController();
  if (olapAbortCtrl) olapAbortCtrl.abort();
}

async function selectDataset(id) {
  const ds = findDataset(id);
  if (!ds) { clearSelection('The selected dataset no longer exists.'); return; }
  if (!ds.selectable) {
    // Not loaded yet: resume the ingestion flow instead of switching analytics to it.
    const sel = $('#dataset-select');
    if (sel) sel.value = state.datasetId || '';
    openIngestModal({ datasetId: id });
    return;
  }
  resetDatasetRequests();
  state.datasetId = id;
  try { localStorage.setItem(SELECTED_DATASET_KEY, id); } catch (_) { /* storage unavailable */ }
  const sel = $('#dataset-select');
  if (sel) sel.value = id;
  setStatus(ds.display_name);
  setDatasetDependentVisibility(true);
  olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));
  olapState.dataset_id = id;
  olapStateHistory = [];
  olapLastResponse = null;
  olapFilterOptions = null;
  setLoadingState();
  await refreshAll();
}

function clearSelection(message) {
  resetDatasetRequests();
  state.datasetId = null;
  try { localStorage.removeItem(SELECTED_DATASET_KEY); } catch (_) { /* storage unavailable */ }
  const sel = $('#dataset-select');
  if (sel) sel.value = '';
  olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));
  olapStateHistory = [];
  olapLastResponse = null;
  setStatus(message || 'No dataset selected');
  setDatasetDependentVisibility(false);
  setNoDatasetState();
}

function initDatasetControls() {
  const sel = $('#dataset-select');
  if (sel) {
    sel.addEventListener('change', () => {
      const id = sel.value;
      if (!id) { clearSelection(); return; }
      if (id !== state.datasetId || !findDataset(id)?.selectable) selectDataset(id);
    });
  }

  const btnRemove = $('#btn-remove-dataset');
  if (btnRemove) {
    btnRemove.addEventListener('click', async () => {
      const id = sel ? sel.value : state.datasetId;
      const ds = findDataset(id);
      if (!ds) {
        alert('Choose a dataset in the list first.');
        return;
      }
      const ok = confirm(
        `Delete "${ds.display_name}"?\n\nThis permanently deletes the uploaded file, its warehouse ` +
        'and its data-quality audit from the server. This cannot be undone.'
      );
      if (!ok) return;
      btnRemove.disabled = true;
      try {
        await api(`${API}/datasets/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (state.datasetId === id) clearSelection('Dataset deleted');
        await loadDatasets();
        await refreshSamplesOffer();
      } catch (err) {
        alert(`Could not delete the dataset: ${err.message}`);
      } finally {
        btnRemove.disabled = false;
      }
    });
  }

  $$('[data-action="open-upload"]').forEach(btn => btn.addEventListener('click', () => openIngestModal()));
  $$('[data-action="load-sample"]').forEach(btn => btn.addEventListener('click', () => {
    openIngestModal({ sampleId: btn.dataset.sample || 'online_retail_ii' });
  }));
}

async function refreshSamplesOffer() {
  try {
    const res = await api(`${API}/datasets/samples`);
    state.samples = res.samples || [];
  } catch (_) {
    state.samples = [];
  }
  const available = state.samples.find(s => s.available);
  $$('[data-action="load-sample"]').forEach(btn => {
    btn.hidden = !available;
    if (available) {
      btn.dataset.sample = available.sample_id;
      btn.title = `${available.label} (${fmtBytes(available.size_bytes)})`;
    }
  });
}

function setNoDatasetState() {
  const msg = 'Select or upload a dataset to see this analysis.';
  const ids = ['#kpi-revenue', '#kpi-units', '#kpi-orders', '#kpi-aov', '#kpi-customers', '#kpi-products'];
  ids.forEach(id => { const el = $(id); if (el) el.textContent = '—'; });
  const dr = $('#date-range'); if (dr) dr.textContent = 'No dataset selected';
  const rows = { '#tbody-trends': 5, '#tbody-products': 4, '#tbody-geo': 3, '#tbody-season': 3, '#tbody-rfm': 5, '#tbody-rules': 5 };
  Object.entries(rows).forEach(([id, span]) => {
    const tb = $(id);
    if (tb) tb.innerHTML = `<tr><td colspan="${span}" class="center placeholder">${msg}</td></tr>`;
  });
  ['#customer-dist', '#rfm-grid', '#ml-container', '#bundles-list', '#rec-results'].forEach(id => {
    const el = $(id); if (el) el.innerHTML = `<p class="placeholder" style="padding:.5rem">${msg}</p>`;
  });
  ['#basket-trans', '#basket-rules', '#basket-lift'].forEach(id => { const el = $(id); if (el) el.textContent = '—'; });
  if (typeof renderAuditEmpty === 'function') renderAuditEmpty(msg);
}

function setLoadingState() {
  const set = (id, text) => { const el = $(id); if (el) el.textContent = text; };
  ['#kpi-revenue', '#kpi-units', '#kpi-orders', '#kpi-aov', '#kpi-customers', '#kpi-products'].forEach(id => set(id, '…'));
  set('#date-range', 'Updating analytics…');
  const rows = {
    '#tbody-trends': [5, 'Loading trends…'], '#tbody-products': [4, 'Loading products…'],
    '#tbody-geo': [3, 'Loading geography…'], '#tbody-season': [3, 'Loading seasonality…'],
    '#tbody-rfm': [5, 'Loading customer segments…'], '#tbody-rules': [5, 'Mining association rules…'],
    '#tbody-olap-records': [4, 'Computing aggregations…'],
  };
  Object.entries(rows).forEach(([id, [span, text]]) => {
    const tb = $(id);
    if (tb) tb.innerHTML = `<tr><td colspan="${span}" class="center placeholder">${text}</td></tr>`;
  });
  const html = {
    '#customer-dist': 'Analyzing customer distribution…', '#rfm-grid': 'Segmenting customers…',
    '#ml-container': 'Evaluating repeat purchase ML models…', '#bundles-list': 'Analyzing co-purchased bundles…',
    '#rec-results': 'Search above to find co-purchased companion items.',
  };
  Object.entries(html).forEach(([id, text]) => { const el = $(id); if (el) el.innerHTML = `<p class="placeholder" style="padding:.5rem">${text}</p>`; });
  ['#basket-trans', '#basket-rules', '#basket-lift', '#olap-kpi-cells', '#olap-kpi-revenue'].forEach(id => set(id, '…'));
  set('#olap-banner-status', 'Loading cube metadata…');
  if (typeof renderAuditLoading === 'function') renderAuditLoading();
}

// Poll datasets that are loading in the background (e.g. the modal was closed mid-load).
let backgroundPoll = null;
function ensureBackgroundPoll() {
  if (backgroundPoll) return;
  backgroundPoll = setInterval(async () => {
    const busy = state.datasets.some(d => d.status === 'processing');
    if (!busy) { clearInterval(backgroundPoll); backgroundPoll = null; return; }
    await loadDatasets();
  }, 2000);
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: EDA (Phase 3)
// ══════════════════════════════════════════════════════════════════════

async function loadEDA() {
  const query = q({});
  const qProd = q({ top_n: 8 });
  const qGeo = q({ top_n: 6 });

  // 1. Overview KPIs
  try {
    const kpi = await dsFetch(`${API}/analytics/eda/overview${query}`);
    const d = kpi.data;
    $('#kpi-revenue').textContent = money(d.total_revenue);
    $('#kpi-units').textContent = num(d.total_units_sold);
    $('#kpi-orders').textContent = num(d.total_transactions);
    $('#kpi-aov').textContent = money(d.average_order_value);
    $('#kpi-customers').textContent = d.has_customer_tracking ? num(d.total_unique_customers) : 'Not tracked';
    $('#kpi-products').textContent = num(d.total_unique_products);

    if (d.temporal_range?.available) {
      const s = d.temporal_range.start_date.split(' ')[0];
      const e = d.temporal_range.end_date.split(' ')[0];
      $('#date-range').textContent = `${s} → ${e} (${d.temporal_range.total_days_span} days)`;
    } else {
      $('#date-range').textContent = 'Non-temporal dataset';
    }

    const badge = $('#data-badge');
    if (badge) {
      if (d.has_customer_tracking) {
        badge.textContent = 'Loaded from warehouse';
        badge.className = 'badge badge-green';
      } else {
        badge.textContent = 'No customer IDs in this dataset';
        badge.className = 'badge badge-amber';
      }
    }
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('KPI error:', err);
    $('#kpi-revenue').textContent = '—';
    $('#date-range').textContent = 'Dataset loaded';
  }

  // 2. Trends
  try {
    const trends = await dsFetch(`${API}/analytics/eda/trends${query}`);
    renderTrends(trends.data?.monthly_trends || []);
  } catch (err) {
    if (isCancelled(err)) return;
    renderTrends([]);
  }

  // 3. Products
  try {
    const prods = await dsFetch(`${API}/analytics/eda/products${qProd}`);
    const items = (prods.data?.top_products_by_revenue?.length)
      ? prods.data.top_products_by_revenue
      : (prods.data?.top_products_by_volume || []);
    renderProducts(items);
  } catch (err) {
    if (isCancelled(err)) return;
    renderProducts([]);
  }

  // 4. Geography
  try {
    const geo = await dsFetch(`${API}/analytics/eda/geography${qGeo}`);
    renderGeo(geo.data?.geography_breakdown || []);
  } catch (err) {
    if (isCancelled(err)) return;
    renderGeo([]);
  }

  // 5. Seasonality
  try {
    const season = await dsFetch(`${API}/analytics/eda/seasonality${query}`);
    $('#peak-day').textContent = season.data?.peak_shopping_day || '—';
    $('#peak-hour').textContent = season.data?.peak_shopping_hour || '—';
    renderSeason(season.data?.day_of_week_distribution || []);
  } catch (err) {
    if (isCancelled(err)) return;
    renderSeason([]);
  }

  // 6. Customer distribution
  try {
    const cust = await dsFetch(`${API}/analytics/eda/customer-distribution${query}`);
    renderCustDist(cust.data || { available: false, reason: 'Distribution unavailable' });
  } catch (err) {
    if (isCancelled(err)) return;
    renderCustDist({ available: false, reason: err.message || 'Distribution unavailable' });
  }
}

function renderTrends(rows) {
  const tb = $('#tbody-trends');
  if (!tb) return;
  if (!rows.length) { tb.innerHTML = '<tr><td colspan="5" class="center placeholder">No data</td></tr>'; return; }
  const max = Math.max(...rows.map(r => r.revenue), 1);
  tb.innerHTML = rows.slice(-12).map(r => {
    const pct = Math.min(Math.round(r.revenue / max * 100), 100);
    const g = r.growth_rate_pct;
    const gBadge = g != null
      ? `<span class="badge ${g >= 0 ? 'badge-green' : 'badge-amber'}">${g > 0 ? '+' : ''}${g}%</span>`
      : '<span class="badge badge-slate">—</span>';
    return `<tr>
      <td><strong>${r.period}</strong></td>
      <td>${money(r.revenue)}</td>
      <td><div class="progress" style="width:70px"><div class="progress-fill" style="width:${pct}%"></div></div></td>
      <td>${num(r.orders)}</td>
      <td>${gBadge}</td>
    </tr>`;
  }).join('');
}

function renderProducts(rows) {
  const tb = $('#tbody-products');
  if (!tb) return;
  if (!rows.length) { tb.innerHTML = '<tr><td colspan="4" class="center placeholder">No product data detected</td></tr>'; return; }
  tb.innerHTML = rows.map((p, i) => {
    const metricStr = p.revenue ? money(p.revenue) : `${num(p.units_sold || p.order_appearances)} sales`;
    const shareStr = (p.revenue_share_pct != null && p.revenue)
      ? `${p.revenue_share_pct}%`
      : (p.volume_share_pct != null ? `${p.volume_share_pct}% vol` : '—');
    return `<tr>
      <td><strong>#${i + 1}</strong></td>
      <td>${esc(p.product)}</td>
      <td>${metricStr}</td>
      <td><span class="badge badge-green">${shareStr}</span></td>
    </tr>`;
  }).join('');
}

function renderGeo(rows) {
  const tb = $('#tbody-geo');
  if (!tb) return;
  if (!rows.length) { tb.innerHTML = '<tr><td colspan="3" class="center placeholder">No geographic data</td></tr>'; return; }
  tb.innerHTML = rows.map(r => `<tr>
    <td><strong>${esc(r.region)}</strong></td>
    <td>${money(r.revenue)}</td>
    <td><span class="badge badge-green">${r.revenue_share_pct}%</span></td>
  </tr>`).join('');
}

function renderSeason(rows) {
  const tb = $('#tbody-season');
  if (!tb) return;
  tb.innerHTML = rows.map(d => `<tr>
    <td><strong>${d.day_name}</strong></td>
    <td>${money(d.revenue)}</td>
    <td><span class="badge badge-blue">${d.revenue_share_pct}%</span></td>
  </tr>`).join('');
}

function renderCustDist(data) {
  const el = $('#customer-dist');
  if (!el) return;

  if (!data.available) {
    let html = `<p style="color:var(--text-secondary);font-size:.82rem"><strong>Note:</strong> ${esc(data.reason)}</p>`;
    if (data.basket_distribution?.available) {
      const bd = data.basket_distribution;
      html += `<div style="margin-top:.6rem;background:var(--slate-50);padding:.7rem;border-radius:var(--radius-sm);font-size:.82rem">
        <p>Total Baskets: <strong>${num(bd.total_baskets)}</strong></p>
        <p>Avg Basket Spend: <strong>${money(bd.mean_basket_revenue)}</strong></p>
        <p>Avg Units/Basket: <strong>${bd.mean_basket_units}</strong></p>
      </div>`;
    }
    el.innerHTML = html;
    return;
  }

  const p = data.pareto_analysis || {};
  el.innerHTML = `
    <div class="banner" style="margin-bottom:.6rem">
      Pareto 80/20: Top 20% of customers → <strong>${p.revenue_share_by_top_20_pct || 0}%</strong> of revenue
    </div>
    <div class="row">
      <div class="col-half" style="background:var(--slate-50);padding:.65rem;border-radius:var(--radius-sm)">
        <span style="font-size:.7rem;color:var(--text-muted)">Mean Spend</span>
        <p style="font-size:1.1rem;font-weight:700;color:var(--emerald-900)">${money(data.spend_summary.mean_spend)}</p>
      </div>
      <div class="col-half" style="background:var(--slate-50);padding:.65rem;border-radius:var(--radius-sm)">
        <span style="font-size:.7rem;color:var(--text-muted)">Median Spend</span>
        <p style="font-size:1.1rem;font-weight:700;color:var(--emerald-900)">${money(data.spend_summary.median_spend)}</p>
      </div>
    </div>
  `;
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: RFM Segmentation (Phase 4)
// ══════════════════════════════════════════════════════════════════════

async function loadRFM() {
  const grid = $('#rfm-grid');
  const tb = $('#tbody-rfm');
  if (!grid) return;

  try {
    const json = await dsFetch(`${API}/analytics/rfm/segments${q({ k: 4 })}`);

    if (!json.data?.is_supported) {
      grid.innerHTML = `<div class="warn-card" style="width:100%">
        <h3>Segmentation Unavailable</h3>
        <p>${esc(json.data?.reason || 'Dataset lacks customer identifiers.')}</p>
        <p style="margin-top:.35rem;font-size:.78rem;color:var(--text-muted)">Upload an e-commerce or loyalty dataset with customer IDs.</p>
      </div>`;
      if (tb) tb.innerHTML = '<tr><td colspan="5" class="center placeholder">No data</td></tr>';
      return;
    }

    const segs = json.data.segments || [];
    const meta = json.data.model_metadata || {};
    $('#rfm-meta').textContent = `K-Means (k=${meta.k_clusters || 4}) · Silhouette: ${meta.silhouette_score || '—'} · ${num(meta.total_customers_clustered)} customers`;

    grid.innerHTML = segs.map(s => `
      <div class="col-quarter"><div class="seg-card">
        <div class="seg-header">
          <span class="seg-name">${esc(s.segment_name)}</span>
          <span class="badge badge-green">${s.customer_share_pct}%</span>
        </div>
        <p class="seg-desc">${esc(s.description)}</p>
        <div class="seg-metrics">
          <div>Recency: <strong>${s.mean_recency_days}d</strong></div>
          <div>Orders: <strong>${s.mean_frequency_orders}</strong></div>
          <div>Spend: <strong>${money(s.mean_monetary_spend)}</strong></div>
          <div>Rev Share: <strong>${s.revenue_share_pct}%</strong></div>
        </div>
        <div class="seg-strategy">${esc(s.strategy)}</div>
      </div></div>
    `).join('');

    if (tb && json.data.sample_customer_assignments) {
      tb.innerHTML = json.data.sample_customer_assignments.map(c => `<tr>
        <td><strong>${esc(c.customer_id)}</strong></td>
        <td>${c.recency} days</td>
        <td>${c.frequency} orders</td>
        <td>${money(c.monetary)}</td>
        <td><span class="badge badge-green">${esc(c.segment_name)}</span></td>
      </tr>`).join('');
    }
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('RFM error:', err);
    grid.innerHTML = `<div class="warn-card" style="width:100%"><h3>Segmentation failed</h3><p>${esc(err.message)}</p></div>`;
  }
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Repeat Purchase ML (Phase 4)
// ══════════════════════════════════════════════════════════════════════

async function loadML() {
  const el = $('#ml-container');
  if (!el) return;

  try {
    const json = await dsFetch(`${API}/analytics/repeat-purchase/train`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dataset_id: state.datasetId, prediction_window_days: 30, random_state: 42 })
    });

    if (!json.data?.is_supported) {
      el.innerHTML = `<div class="warn-card">
        <h3>Repeat Purchase ML Unavailable</h3>
        <p>${esc(json.data?.reason || 'Dataset not suitable for temporal ML.')}</p>
      </div>`;
      return;
    }

    const d = json.data;
    const lr = d.models.logistic_regression;
    const rf = d.models.random_forest;
    const base = d.models.baseline;

    el.innerHTML = `
      <div class="banner">
        Temporal Split: Features up to <strong>${esc(d.window_metadata.cutoff_date)}</strong> · Forward 30-day repurchase rate: <strong>${d.window_metadata.repurchase_rate_pct}%</strong>
      </div>

      <div class="row">
        <div class="col-half"><div class="card">
          <div class="card-header"><span class="card-title">Model Benchmark</span></div>
          <div class="table-wrap"><table class="tbl">
            <thead><tr><th>Model</th><th>Accuracy</th><th>Precision</th><th>Recall</th><th>ROC-AUC</th></tr></thead>
            <tbody>
              <tr><td>Baseline</td><td>${base.accuracy}</td><td>—</td><td>—</td><td>0.500</td></tr>
              <tr><td><strong>Logistic Regression</strong></td><td>${lr.accuracy}</td><td>${lr.precision}</td><td>${lr.recall}</td><td><strong>${lr.roc_auc}</strong></td></tr>
              <tr><td><strong>Random Forest</strong></td><td>${rf.accuracy}</td><td>${rf.precision}</td><td>${rf.recall}</td><td><strong>${rf.roc_auc}</strong></td></tr>
            </tbody>
          </table></div>
          <p style="margin-top:.6rem;font-size:.78rem;color:var(--emerald-800);font-weight:600">🏆 Best: ${esc(d.best_performing_model)}</p>
        </div></div>

        <div class="col-half"><div class="card">
          <div class="card-header"><span class="card-title">Feature Importance</span></div>
          <div class="table-wrap"><table class="tbl">
            <thead><tr><th>Feature</th><th>Importance</th></tr></thead>
            <tbody>
              ${(d.feature_importance.random_forest_importances || []).slice(0, 5).map(f => `<tr>
                <td><strong>${esc(f.feature)}</strong></td>
                <td><span class="badge badge-green">${f.importance_pct}%</span></td>
              </tr>`).join('')}
            </tbody>
          </table></div>
          <p style="margin-top:.6rem;font-size:.78rem;color:var(--text-secondary)">${esc(d.academic_interpretation)}</p>
        </div></div>
      </div>
    `;
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('ML error:', err);
    el.innerHTML = `<div class="warn-card"><h3>Repeat Purchase ML failed</h3><p>${esc(err.message)}</p></div>`;
  }
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Market Basket (Phase 5)
// ══════════════════════════════════════════════════════════════════════

function basketThresholds() {
  const s = parseFloat($('#inp-support')?.value) / 100 || 0.02;
  const c = parseFloat($('#inp-confidence')?.value) / 100 || 0.30;
  return [s, c];
}

function initBasket() {
  const mineBtn = $('#btn-mine');
  if (mineBtn) mineBtn.onclick = () => {
    if (!state.datasetId) return;
    loadBasket(...basketThresholds());
  };

  const recBtn = $('#btn-rec');
  if (recBtn) recBtn.onclick = searchRec;
}

async function loadBasket(minSup = 0.02, minConf = 0.30) {
  const tb = $('#tbody-rules');
  if (!tb || !state.datasetId) return;
  tb.innerHTML = '<tr><td colspan="5" class="center placeholder">Mining with Apriori…</td></tr>';

  try {
    const json = await dsFetch(`${API}/analytics/basket/mine`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dataset_id: state.datasetId, min_support: minSup, min_confidence: minConf, min_lift: 1.0, sample_size: 15000 })
    });

    if (!json.data?.is_supported) {
      $('#basket-trans').textContent = '—';
      $('#basket-rules').textContent = '0';
      $('#basket-lift').textContent = '—';
      tb.innerHTML = `<tr><td colspan="5" class="center" style="color:#92400e">${esc(json.data?.reason || 'Market Basket Analysis is not supported for this dataset.')}</td></tr>`;
      const bl = $('#bundles-list');
      if (bl) bl.innerHTML = '<p class="placeholder">No co-purchased bundles available.</p>';
      return;
    }

    const m = json.data.metadata || {};
    $('#basket-trans').textContent = num(m.total_transactions_analyzed);
    $('#basket-rules').textContent = num(m.association_rules_discovered);
    $('#basket-lift').textContent = (m.max_lift_achieved || 0).toFixed(2);

    const rules = json.data.rules || [];
    if (!rules.length) {
      tb.innerHTML = '<tr><td colspan="5" class="center placeholder">No rules found — try lower thresholds.</td></tr>';
    } else {
      tb.innerHTML = rules.slice(0, 15).map(r => `<tr>
        <td><strong>${esc(r.antecedent_str)}</strong></td>
        <td>${esc(r.consequent_str)}</td>
        <td><span class="badge badge-slate">${r.support_pct}%</span></td>
        <td><span class="badge badge-blue">${r.confidence_pct}%</span></td>
        <td><span class="badge badge-green" style="font-weight:700">${r.lift}x</span></td>
      </tr>`).join('');
    }

    const bl = $('#bundles-list');
    if (bl && json.data.top_bundles) {
      bl.innerHTML = json.data.top_bundles.slice(0, 6).map(b => `
        <div class="bundle-item">
          <div class="bundle-items">${b.items.map(esc).join(' + ')}</div>
          <div class="bundle-stats">Support: <strong>${b.support_pct}%</strong> · Co-purchased in <strong>${b.basket_count}</strong> baskets</div>
        </div>
      `).join('');
    }
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('Basket error:', err);
    $('#basket-trans').textContent = '—';
    $('#basket-rules').textContent = '0';
    $('#basket-lift').textContent = '—';
    tb.innerHTML = `<tr><td colspan="5" class="center" style="color:#b91c1c">Failed to mine association rules: ${esc(err.message)}</td></tr>`;
    const bl = $('#bundles-list');
    if (bl) bl.innerHTML = '<p class="placeholder">No co-purchased bundles available.</p>';
  }
}

async function searchRec() {
  const input = $('#inp-rec');
  const div = $('#rec-results');
  if (!input || !div) return;
  const query = input.value.trim();
  if (!query || !state.datasetId) return;

  div.innerHTML = '<p class="placeholder">Searching…</p>';
  try {
    const json = await dsFetch(`${API}/analytics/basket/recommend${q({ product_query: query, top_n: 5 })}`);
    const recs = json.data.recommendations || [];

    if (!recs.length) {
      div.innerHTML = `<p class="placeholder">No companions found for "${esc(query)}".</p>`;
      return;
    }

    div.innerHTML = recs.map(r => `
      <div class="rec-item">
        <div>
          <div class="rec-product">${esc(r.recommended_product)}</div>
          <div class="rec-trigger">Triggered by: ${esc(r.trigger_product)}</div>
        </div>
        <div class="rec-metrics">
          <span class="badge badge-green" style="font-weight:700">${r.lift}x</span>
          <div style="font-size:.7rem;color:var(--emerald-800);font-weight:600;margin-top:.15rem">${r.confidence_pct}% conf</div>
        </div>
      </div>
    `).join('');
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('Rec error:', err);
    div.innerHTML = `<p class="placeholder">Recommendation search failed: ${esc(err.message)}</p>`;
  }
}

// ══════════════════════════════════════════════════════════════════════
// ══════════════════════════════════════════════════════════════════════
// ══════════════════════════════════════════════════════════════════════
// MODULE 7: 3D OLAP Cube Visualizer & Multidimensional Engine (v2)
// ══════════════════════════════════════════════════════════════════════
// Zero fake data: All metrics and dimensions come from DuckDB star schema.
// Strict visual language: LIT, CONTEXT, GHOST, TOTAL, HIDDEN roles. No glow.

let olapScene, olapCamera, olapRenderer, olapControls;
let olapCubeGroup = null;
let olapWireframeBox = null;
let olapMeshes = [];         // cell mesh tracking
let hoveredCellMesh = null;
let olapRaycaster, olapPointer;
let olapInitialized = false;
let olapClock = null;
let olapPointerDownPos = { x: 0, y: 0 };
let olapIsDragging = false;
let olapAnimId = null;
let olapIsAnimating = false;
let olapResizeObserver = null;
let olapAbortCtrl = null;
let olapRequestId = 0;

// Animation Tween State
let olapTween = null; // { startTime, duration, updateFn, onComplete }

// ── OLAP State (Single Source of Truth) ──────────────────────────────
const OLAP_INITIAL_STATE = {
  dataset_id: null,
  levels: { time: 'year', geo: 'country', product: 'product' },
  filters: { time: [], geo: [], product: [], customers: [], exclude_service_codes: false },
  focus: { kind: 'none', axis: null, value: null, members: [], axes: {} },
  axisOrder: ['time', 'geo', 'product'],
  measure: 'revenue',
  showTotals: false,
  topN: 6,
  scale: 'linear', // 'linear' = equal cubes (default), 'sqrt', 'log'
  hideContext: false,
};

let olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));
let olapStateHistory = [];   // Undo history stack
let olapLastResponse = null; // Cached query response
let olapFilterOptions = null; // Filter options from DuckDB
let olapSelectedOp = 'rollup';

function olapPushState() {
  olapStateHistory.push(JSON.parse(JSON.stringify(olapState)));
  if (olapStateHistory.length > 50) olapStateHistory.shift();
  const undoBtn = $('#olap-btn-undo');
  if (undoBtn) undoBtn.disabled = olapStateHistory.length === 0;
}

function olapUndo() {
  if (olapStateHistory.length === 0) return;
  olapState = olapStateHistory.pop();
  const undoBtn = $('#olap-btn-undo');
  if (undoBtn) undoBtn.disabled = olapStateHistory.length === 0;
  olapSyncControlsFromState();
  olapRefresh();
}

function olapReset() {
  olapPushState();
  const currentDs = state.datasetId;
  olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));
  olapState.dataset_id = currentDs;

  olapSyncControlsFromState();

  if (olapCamera && olapControls) {
    olapCamera.position.set(13, 11, 16);
    olapControls.target.set(0, 0, 0);
    olapControls.update();
  }

  const pill = $('#cube-status-pill');
  if (pill) {
    pill.textContent = 'Ready';
    pill.className = 'badge badge-green';
  }

  olapRefresh();
}

function olapClearFocus() {
  if (olapState.focus.kind !== 'none') {
    olapPushState();
    olapState.focus = { kind: 'none', axis: null, value: null, members: [], axes: {} };
    olapRefresh();
  }
}

function olapSyncControlsFromState() {
  const selMeasure = $('#olap-sel-measure');
  if (selMeasure) selMeasure.value = olapState.measure;
  const selScale = $('#olap-sel-scale');
  if (selScale) selScale.value = olapState.scale;
  const topN = $('#olap-top-n');
  if (topN) topN.value = String(olapState.topN);
  const timeLvl = $('#olap-sel-time-level');
  if (timeLvl) timeLvl.value = olapState.levels.time;
  const prodLvl = $('#olap-sel-prod-level');
  if (prodLvl) prodLvl.value = olapState.levels.product;
  const chkHide = $('#olap-chk-hide-context');
  if (chkHide) chkHide.checked = Boolean(olapState.hideContext);

  const cubeStatus = $('#olap-cube-status');
  if (cubeStatus) cubeStatus.style.display = olapState.showTotals ? 'inline-block' : 'none';

  $$('#olap-op-buttons .olap-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.op === olapSelectedOp);
  });
  showOpControls(olapSelectedOp);
}

// ── Formatting Helpers ───────────────────────────────────────────────

function formatAxisName(axis) {
  const names = { time: 'Time', geo: 'Geography', product: 'Product' };
  return names[axis] || axis;
}

function formatLevelName(axis, level) {
  if (!level || level === 'all') return 'All';
  return level.charAt(0).toUpperCase() + level.slice(1);
}

function updateBreadcrumb() {
  const el = $('#olap-breadcrumb-text');
  if (!el) return;
  const parts = [];
  parts.push(`Time: <strong>${formatLevelName('time', olapState.levels.time)}</strong>`);
  parts.push(`Geo: <strong>${formatLevelName('geo', olapState.levels.geo)}</strong>`);
  parts.push(`Product: <strong>${formatLevelName('product', olapState.levels.product)}</strong>`);

  if (olapState.focus.kind === 'slice') {
    parts.push(`[Slice: ${esc(formatAxisName(olapState.focus.axis))} = ${esc(olapState.focus.value)}]`);
  } else if (olapState.focus.kind === 'dice') {
    parts.push(`[Dice: Multi-Axis Sub-Cube]`);
  } else if (olapState.focus.kind === 'drilldown') {
    parts.push(`[Drill-Down: ${esc(olapState.focus.value)}]`);
  } else if (olapState.showTotals) {
    parts.push(`[CUBE: Subtotals & Grand Total Active]`);
  }

  el.innerHTML = parts.join(' · ');
}

// ── Cell Role Logic (Single Source of Truth) ─────────────────────────
// Roles: LIT (active), CONTEXT (dark faint), GHOST (zero sales), TOTAL (subtotals), HIDDEN

function getCellRole(cell, state) {
  const isEmpty = Boolean(cell.is_empty);
  const isTotal = cell.grouping && Object.values(cell.grouping).some(v => v === 1);

  if (state.focus.kind === 'none') {
    if (isTotal) return 'TOTAL';
    if (isEmpty) return 'GHOST';
    return 'LIT';
  }

  if (state.focus.kind === 'slice') {
    const axis = state.focus.axis;
    const fixedVal = state.focus.value;
    const isSliceLayer = String(cell.coords?.[axis]) === String(fixedVal);

    if (isSliceLayer) {
      if (isTotal) return 'TOTAL';
      if (isEmpty) return 'GHOST';
      return 'LIT';
    } else {
      return state.hideContext ? 'HIDDEN' : 'CONTEXT';
    }
  }

  if (state.focus.kind === 'dice') {
    const diceAxes = state.focus.axes || {};
    let insideDice = true;
    for (const [ax, members] of Object.entries(diceAxes)) {
      if (members && members.length > 0) {
        const cellVal = String(cell.coords?.[ax] || '');
        if (!members.map(String).includes(cellVal)) {
          insideDice = false;
          break;
        }
      }
    }

    if (insideDice) {
      if (isTotal) return 'TOTAL';
      if (isEmpty) return 'GHOST';
      return 'LIT';
    } else {
      return state.hideContext ? 'HIDDEN' : 'CONTEXT';
    }
  }

  if (state.focus.kind === 'drilldown') {
    const axis = state.focus.axis;
    const parentVal = state.focus.value;
    const isChild = !parentVal || String(cell.coords?.[axis]).includes(String(parentVal));

    if (isChild) {
      if (isEmpty) return 'GHOST';
      return 'LIT';
    } else {
      return state.hideContext ? 'HIDDEN' : 'CONTEXT';
    }
  }

  if (state.focus.kind === 'total') {
    const targetCoords = state.focus.axes || {};
    let matches = true;
    for (const [ax, val] of Object.entries(targetCoords)) {
      if (val && val !== '__ALL__' && String(cell.coords?.[ax]) !== String(val)) {
        matches = false;
        break;
      }
    }
    if (matches) {
      if (isEmpty) return 'GHOST';
      return isTotal ? 'TOTAL' : 'LIT';
    } else {
      return state.hideContext ? 'HIDDEN' : 'CONTEXT';
    }
  }

  return 'LIT';
}

// ── Color Palette: Sequential ramp (Lightness >= 45%) ────────────────
// From #4F7CAC through #0D9488 to #2DD4BF
function getLitColor(intensity) {
  const t = Math.max(0, Math.min(1, intensity));
  const hue = 210 - t * 44;
  const sat = 50 + t * 40;
  const light = 45 + t * 20; // 45% -> 65% (Strictly >= 45% per spec)
  return new THREE.Color(`hsl(${Math.round(hue)}, ${Math.round(sat)}%, ${Math.round(light)}%)`);
}

// ── Query Execution & UI Refresh ─────────────────────────────────────

async function olapRefresh(operation = null, opParams = null) {
  if (!state.datasetId) return;
  olapState.dataset_id = state.datasetId;
  const gen = state.generation;
  const overlay = $('#olap-loading-overlay');
  if (overlay) overlay.style.display = 'flex';

  const pill = $('#cube-status-pill');
  if (pill) {
    pill.textContent = 'Querying SQL…';
    pill.className = 'badge badge-slate';
  }

  if (olapAbortCtrl) olapAbortCtrl.abort();
  olapAbortCtrl = new AbortController();
  const thisReqId = ++olapRequestId;

  try {
    const payload = {
      state: olapState,
      operation: operation,
      op_params: opParams,
    };

    const res = await api(`${API}/olap/query`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: olapAbortCtrl.signal,
    });

    if (thisReqId !== olapRequestId || gen !== state.generation) return;

    olapLastResponse = res;
    if (res.state) {
      olapState = { ...res.state, hideContext: olapState.hideContext };
      olapSyncControlsFromState();
    }

    renderOlapKPIs(res);
    renderAggregationTable(res);
    renderInfoPanel(res);
    renderCubeBlocks(res);
    updateBreadcrumb();

    if (pill) {
      pill.textContent = 'Ready';
      pill.className = 'badge badge-green';
    }
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('OLAP Query failed:', err);
    if (pill) {
      pill.textContent = 'Error';
      pill.className = 'badge badge-red';
      pill.title = err.message || '';
    }
  } finally {
    if (overlay) overlay.style.display = 'none';
  }
}

// ── Render 2D UI Components ──────────────────────────────────────────

function renderOlapKPIs(res) {
  const totals = res.totals || {};
  const kpiRev = $('#olap-kpi-revenue');
  const kpiInv = $('#olap-kpi-invoices');
  const kpiCells = $('#olap-kpi-cells');
  const kpiOp = $('#olap-kpi-op');
  const subOp = $('#olap-kpi-records-sub');
  const metricSub = $('#olap-kpi-metric-sub');

  if (metricSub) {
    metricSub.textContent = olapState.measure === 'revenue' ? 'Revenue (£)' :
      (olapState.measure === 'quantity' ? 'Quantity (units)' : 'Invoices (count)');
  }

  if (kpiRev) {
    const gt = totals.grand_total ? parseFloat(totals.grand_total) : 0;
    kpiRev.textContent = `£${num(gt)}`;
  }
  if (kpiInv) {
    kpiInv.textContent = num(totals.row_count || 0);
  }
  if (kpiCells) {
    const activeCount = (res.cells || []).filter(c => !c.is_empty).length;
    kpiCells.textContent = `${activeCount} / ${totals.cell_count || (res.cells || []).length}`;
  }
  if (kpiOp) {
    kpiOp.textContent = (res.meta?.op || 'READY').toUpperCase();
  }
  if (subOp) {
    subOp.textContent = `${res.meta?.elapsed_ms || 0} ms · DuckDB SQL`;
  }
}

function renderAggregationTable(res) {
  const thead = $('#olap-table-head');
  const tbody = $('#tbody-olap-records');
  const badge = $('#olap-records-badge');
  const title = $('#olap-table-title');

  const order = olapState.axisOrder || ['time', 'geo', 'product'];
  const cells = res.cells || [];
  const nonEmpties = cells.filter(c => !c.is_empty);

  if (badge) badge.textContent = `${nonEmpties.length} populated cells`;
  if (title) {
    title.textContent = olapState.focus.kind === 'slice' ?
      `2D Slice Plane (${formatAxisName(olapState.focus.axis)} = ${olapState.focus.value})` :
      'Multidimensional Aggregation Table';
  }

  if (thead) {
    thead.innerHTML = `<tr>
      <th>${formatAxisName(order[0])}</th>
      <th>${formatAxisName(order[1])}</th>
      ${order.length > 2 ? `<th>${formatAxisName(order[2])}</th>` : ''}
      <th>Revenue (£)</th>
      <th>Quantity</th>
      <th>Invoices</th>
    </tr>`;
  }

  if (tbody) {
    if (nonEmpties.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" class="center placeholder">No sales found for current parameters.</td></tr>';
      return;
    }

    tbody.innerHTML = nonEmpties.slice(0, 30).map(c => {
      const coords = c.coords || {};
      const isSubtotal = c.grouping && Object.values(c.grouping).some(v => v === 1);
      const bgStyle = isSubtotal ? 'style="background:#f0fdf4;font-weight:600;"' : '';
      return `<tr ${bgStyle}>
        <td>${esc(String(coords[order[0]] || '—'))}</td>
        <td>${esc(String(coords[order[1]] || '—'))}</td>
        ${order.length > 2 ? `<td>${esc(String(coords[order[2]] || '—'))}</td>` : ''}
        <td style="font-family:monospace;font-weight:600;">£${esc(c.revenue || '0.00')}</td>
        <td>${num(c.quantity || 0)}</td>
        <td>${num(c.invoices || 0)}</td>
      </tr>`;
    }).join('');
  }
}

function renderInfoPanel(res) {
  const sqlEl = $('#olap-sql-display');
  const infoEl = $('#olap-info-text');
  const integPanel = $('#olap-integrity-panel');

  if (sqlEl) {
    sqlEl.textContent = res.sql || '-- No query available';
  }

  if (infoEl) {
    const op = res.meta?.op || 'query';
    let msg = `Executed ANSI SQL aggregation in <strong>${res.meta?.elapsed_ms} ms</strong> over DuckDB star schema fact_sales table.`;
    if (op === 'rollup') {
      msg = `<strong>ROLLUP:</strong> Climbed hierarchy level. Axis members aggregated to parent levels in SQL.`;
    } else if (op === 'drilldown') {
      msg = `<strong>DRILL-DOWN:</strong> Descended to detail. Drilled member's children stay lit; context dimmed.`;
    } else if (op === 'slice') {
      msg = `<strong>SLICE:</strong> Fixed dimension <em>${esc(formatAxisName(olapState.focus.axis))} = ${esc(olapState.focus.value)}</em>. Extracted 2D coordinate plane.`;
    } else if (op === 'dice') {
      msg = `<strong>DICE:</strong> Multi-axis range filter applied. Bounded sub-cube highlighted with crisp edge frame.`;
    } else if (op === 'pivot') {
      msg = `<strong>PIVOT:</strong> Reordered axis sequence to [${esc((olapState.axisOrder || []).join(' → '))}]. Zero data change.`;
    } else if (olapState.showTotals) {
      msg = `<strong>CUBE / GROUPING SETS:</strong> All marginal subtotals and corner grand total computed via ANSI SQL.`;
    }
    infoEl.innerHTML = msg;
  }

  // Integrity Check Panel in CUBE mode
  if (integPanel) {
    if (olapState.showTotals && res.totals?.integrity_check) {
      integPanel.style.display = 'block';
      const ic = res.totals.integrity_check;
      $('#integ-base').textContent = `£${ic.base_table_total}`;
      $('#integ-rollup').textContent = `£${ic.rollup_total}`;
      $('#integ-cube').textContent = `£${ic.cube_total}`;
      $('#integ-all').textContent = `£${res.totals.grand_total}`;
    } else {
      integPanel.style.display = 'none';
    }
  }

  // Dynamic Date Footnote
  const fnDate = $('#olap-footnote-daterange');
  if (fnDate && olapFilterOptions) {
    fnDate.textContent = `Temporal Span: ${olapFilterOptions.date_from || '—'} to ${olapFilterOptions.date_to || '—'}.`;
  }
}

// ── Three.js Scene Setup & Render Loop ───────────────────────────────

function init3DScene() {
  const host = $('#olap-canvas-host');
  if (!host) return;

  const w = Math.max(host.clientWidth || 500, 500);
  const h = Math.max(host.clientHeight || 440, 440);

  olapClock = new THREE.Clock();
  olapScene = new THREE.Scene();
  olapScene.background = new THREE.Color(0x0B1220); // Strict #0B1220 dark neutral background

  olapCamera = new THREE.PerspectiveCamera(48, w / h, 0.1, 1000);
  olapCamera.position.set(13, 11, 16);

  olapRenderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
  olapRenderer.setSize(w, h);
  olapRenderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  host.innerHTML = '';
  host.appendChild(olapRenderer.domElement);

  if (typeof THREE.OrbitControls !== 'undefined') {
    olapControls = new THREE.OrbitControls(olapCamera, olapRenderer.domElement);
    olapControls.enableDamping = true;
    olapControls.dampingFactor = 0.08;
    olapControls.target.set(0, 0, 0);
  }

  // Crisp, clean lighting (No bloom, no glow)
  olapScene.add(new THREE.AmbientLight(0xffffff, 0.75));
  const dirLight = new THREE.DirectionalLight(0xffffff, 0.85);
  dirLight.position.set(20, 25, 15);
  olapScene.add(dirLight);

  // Subtle floor grid
  const grid = new THREE.GridHelper(20, 20, 0x1e293b, 0x0f172a);
  grid.position.y = -7.0;
  olapScene.add(grid);

  olapCubeGroup = new THREE.Group();
  olapScene.add(olapCubeGroup);

  // Raycaster
  olapRaycaster = new THREE.Raycaster();
  olapPointer = new THREE.Vector2();

  // Mouse / Pointer Event Listeners
  host.addEventListener('pointermove', onPointerMove);
  host.addEventListener('pointerleave', onPointerLeave);
  host.addEventListener('pointerdown', (e) => {
    olapPointerDownPos = { x: e.clientX, y: e.clientY };
    olapIsDragging = false;
  });
  window.addEventListener('pointerup', (e) => {
    const dx = Math.abs(e.clientX - olapPointerDownPos.x);
    const dy = Math.abs(e.clientY - olapPointerDownPos.y);
    if (dx > 4 || dy > 4) olapIsDragging = true;
  });
  host.addEventListener('click', onCanvasClick);
  host.addEventListener('dblclick', onCanvasDoubleClick);
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') olapClearFocus();
  });

  if (window.ResizeObserver && host.parentElement) {
    if (olapResizeObserver) olapResizeObserver.disconnect();
    olapResizeObserver = new ResizeObserver(() => handleResize());
    olapResizeObserver.observe(host.parentElement);
  }

  olapInitialized = true;
  startAnimationLoop();
}

function handleResize() {
  const host = $('#olap-canvas-host');
  if (!host || !olapCamera || !olapRenderer) return;
  const w = host.clientWidth || host.parentElement?.clientWidth;
  const h = host.clientHeight || host.parentElement?.clientHeight;
  if (!w || !h || w <= 0 || h <= 0) return;
  olapCamera.aspect = w / h;
  olapCamera.updateProjectionMatrix();
  olapRenderer.setSize(w, h);
}

function startAnimationLoop() {
  const pane = document.getElementById('pane-olap');
  if (olapIsAnimating || !pane || !pane.classList.contains('active')) return;
  olapIsAnimating = true;

  function renderLoop() {
    if (!olapIsAnimating) return;
    olapAnimId = requestAnimationFrame(renderLoop);
    const delta = olapClock ? Math.min(olapClock.getDelta(), 0.1) : 0.016;

    if (olapControls) olapControls.update();

    // Execute active animation tween
    if (olapTween) {
      const elapsed = Date.now() - olapTween.startTime;
      const progress = Math.min(1.0, elapsed / olapTween.duration);
      // Ease in-out cubic
      const ease = progress < 0.5 ? 4 * progress * progress * progress : 1 - Math.pow(-2 * progress + 2, 3) / 2;
      olapTween.updateFn(ease);
      if (progress >= 1.0) {
        if (olapTween.onComplete) olapTween.onComplete();
        olapTween = null;
      }
    }

    if (olapRenderer && olapScene && olapCamera) {
      olapRenderer.render(olapScene, olapCamera);
    }
  }

  renderLoop();
}

// ── Render 3D Cube Blocks & Geometry ─────────────────────────────────

function renderCubeBlocks(res) {
  if (!olapInitialized) init3DScene();
  if (!olapCubeGroup) return;

  // Dispose previous meshes & wireframes
  while (olapCubeGroup.children.length > 0) {
    const obj = olapCubeGroup.children[0];
    olapCubeGroup.remove(obj);
    if (obj.geometry) obj.geometry.dispose();
    if (obj.material) {
      if (Array.isArray(obj.material)) obj.material.forEach(m => m.dispose());
      else obj.material.dispose();
    }
  }
  olapMeshes = [];
  hoveredCellMesh = null;

  const order = olapState.axisOrder || ['time', 'geo', 'product'];
  const axes = res.axes || {};
  const cells = res.cells || [];

  // Coordinate index mapping
  const axisSizes = {};
  const axisCoordMaps = {};
  const axisLabelMaps = {};
  for (const a of order) {
    const items = axes[a] || [];
    axisSizes[a] = Math.max(items.length, 1);
    axisCoordMaps[a] = {};
    axisLabelMaps[a] = {};
    items.forEach((item, idx) => {
      axisCoordMaps[a][item.key] = idx;
      axisLabelMaps[a][item.key] = item.label;
    });
  }

  const xSize = axisSizes[order[0]] || 1;
  const ySize = axisSizes[order[1]] || 1;
  const zSize = order.length > 2 ? (axisSizes[order[2]] || 1) : 1;

  const largestAxis = Math.max(xSize, ySize, zSize, 1);
  const cellSpacing = 11.0 / largestAxis;
  const cellSize = cellSpacing * 0.74;

  // Measure values for scaling
  const measure = olapState.measure;
  const scaleMode = olapState.scale;
  const measureValues = cells.map(c => {
    if (c.is_empty) return 0;
    if (measure === 'revenue') return parseFloat(c.revenue || '0');
    if (measure === 'quantity') return c.quantity || 0;
    return c.invoices || 0;
  });
  const maxVal = Math.max(...measureValues, 1);

  function scaleIntensity(v) {
    if (v <= 0) return 0;
    if (scaleMode === 'sqrt') return Math.sqrt(v / maxVal);
    if (scaleMode === 'log') return Math.log1p(v) / Math.log1p(maxVal);
    return v / maxVal;
  }

  const halfX = (xSize * cellSpacing) / 2;
  const halfY = (ySize * cellSpacing) / 2;
  const halfZ = (zSize * cellSpacing) / 2;
  const origin = new THREE.Vector3(-halfX - 1.2, -halfY - 1.2, -halfZ - 1.2);

  // ── Axis Rulers & Direction Arrows ─────────────────────────────────
  const axisColors = [0xef4444, 0x10b981, 0x06b6d4];
  const dirs = [new THREE.Vector3(1, 0, 0), new THREE.Vector3(0, 1, 0), new THREE.Vector3(0, 0, 1)];
  const lengths = [halfX * 2 + 2.4, halfY * 2 + 2.4, halfZ * 2 + 2.4];

  for (let i = 0; i < Math.min(3, order.length); i++) {
    const arrow = new THREE.ArrowHelper(dirs[i], origin, lengths[i], axisColors[i], 0.6, 0.35);
    olapCubeGroup.add(arrow);
  }

  // ── Cell Geometries & Materials ────────────────────────────────────
  const baseBoxGeo = new THREE.BoxGeometry(cellSize, cellSize, cellSize);
  const baseEdgesGeo = new THREE.EdgesGeometry(baseBoxGeo);

  cells.forEach((cell, idx) => {
    const coords = cell.coords || {};
    const xKey = coords[order[0]] || '';
    const yKey = coords[order[1]] || '';
    const zKey = order.length > 2 ? (coords[order[2]] || '') : '';

    const xIdx = axisCoordMaps[order[0]]?.[xKey] ?? 0;
    const yIdx = axisCoordMaps[order[1]]?.[yKey] ?? 0;
    const zIdx = order.length > 2 ? (axisCoordMaps[order[2]]?.[zKey] ?? 0) : 0;

    let xPos = (xIdx - (xSize - 1) / 2) * cellSpacing;
    let yPos = (yIdx - (ySize - 1) / 2) * cellSpacing;
    let zPos = (zIdx - (zSize - 1) / 2) * cellSpacing;

    const val = measureValues[idx] || 0;
    const intensity = scaleIntensity(val);
    const role = getCellRole(cell, olapState);

    // Height mode adjustment
    let currentHeight = cellSize;
    if (scaleMode !== 'linear' && role === 'LIT') {
      currentHeight = Math.max(0.2, cellSize * (0.3 + intensity * 1.5));
    }
    const boxGeo = (currentHeight !== cellSize) ?
      new THREE.BoxGeometry(cellSize, currentHeight, cellSize) : baseBoxGeo;
    const edgesGeo = (currentHeight !== cellSize) ?
      new THREE.EdgesGeometry(boxGeo) : baseEdgesGeo;

    let material, edgeColor, edgeOpacity;

    if (role === 'LIT') {
      material = new THREE.MeshStandardMaterial({
        color: getLitColor(intensity),
        transparent: false,
        opacity: 1.0,
        roughness: 0.35,
        metalness: 0.1,
      });
      edgeColor = 0xE2E8F0; // 1px crisp outline in #E2E8F0
      edgeOpacity = 0.9;
    } else if (role === 'TOTAL') {
      material = new THREE.MeshStandardMaterial({
        color: 0xaad7d4, // Solid #aad7d4 for CUBE totals
        transparent: false,
        opacity: 1.0,
        roughness: 0.4,
      });
      edgeColor = 0x0f766e;
      edgeOpacity = 0.8;
    } else if (role === 'CONTEXT') {
      material = new THREE.MeshStandardMaterial({
        color: 0x111827, // #111827 dark near-black
        transparent: true,
        opacity: 0.14, // 0.10 to 0.18
        depthWrite: false,
      });
      edgeColor = 0x334155; // #334155 edge
      edgeOpacity = 0.25;
    } else if (role === 'GHOST') {
      material = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.0, depthWrite: false });
      edgeColor = 0x64748B; // #64748B outline
      edgeOpacity = 0.4;
    } else { // HIDDEN
      material = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.0, depthWrite: false });
      edgeColor = 0x000000;
      edgeOpacity = 0.0;
    }

    const mesh = new THREE.Mesh(boxGeo, material);
    mesh.position.set(xPos, yPos, zPos);

    // 1px crisp EdgesGeometry outline lines
    const lineMat = new THREE.LineBasicMaterial({
      color: edgeColor,
      transparent: true,
      opacity: edgeOpacity,
    });
    const edgeLines = new THREE.LineSegments(edgesGeo, lineMat);
    mesh.add(edgeLines);

    mesh.userData = {
      ...cell,
      role: role,
      coords: coords,
      axisLabels: {
        [order[0]]: axisLabelMaps[order[0]]?.[xKey] || xKey,
        [order[1]]: axisLabelMaps[order[1]]?.[yKey] || yKey,
        [order[2]]: axisLabelMaps[order[2]]?.[zKey] || zKey,
      },
      gridPos: new THREE.Vector3(xPos, yPos, zPos),
      edgeLines: edgeLines,
    };

    olapCubeGroup.add(mesh);
    olapMeshes.push(mesh);
  });

  // ── Operation-Specific Visual Overlays ─────────────────────────────
  if (olapState.focus.kind === 'slice') {
    const axis = olapState.focus.axis;
    const axisIdx = order.indexOf(axis);
    const slideOffset = cellSpacing * 1.6;

    olapMeshes.forEach(m => {
      if (m.userData.role === 'LIT') {
        if (axisIdx === 0) m.position.x += slideOffset;
        else if (axisIdx === 1) m.position.y += slideOffset;
        else m.position.z += slideOffset;
      }
    });
  } else if (olapState.focus.kind === 'dice') {
    const litMeshes = olapMeshes.filter(m => m.userData.role === 'LIT');
    if (litMeshes.length > 0) {
      const box = new THREE.Box3();
      litMeshes.forEach(m => box.expandByObject(m));
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      box.getSize(size);
      box.getCenter(center);

      const diceBoxGeo = new THREE.BoxGeometry(size.x + 0.3, size.y + 0.3, size.z + 0.3);
      const diceEdgesGeo = new THREE.EdgesGeometry(diceBoxGeo);
      const diceLineMat = new THREE.LineBasicMaterial({
        color: 0xE2E8F0,
        linewidth: 2,
        transparent: true,
        opacity: 0.95,
      });
      const diceBox = new THREE.LineSegments(diceEdgesGeo, diceLineMat);
      diceBox.position.copy(center);
      olapCubeGroup.add(diceBox);
      olapWireframeBox = diceBox;
    }
  }

  updateAxisHud();
}

// ── Raycasting & Interactions ────────────────────────────────────────

function onPointerMove(event) {
  const host = $('#olap-canvas-host');
  if (!host || !olapCamera || !olapRaycaster) return;

  const rect = host.getBoundingClientRect();
  olapPointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  olapPointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;

  olapRaycaster.setFromCamera(olapPointer, olapCamera);
  const candidateMeshes = olapMeshes.filter(m => m.userData?.role === 'LIT' || m.userData?.role === 'TOTAL');
  const intersects = olapRaycaster.intersectObjects(candidateMeshes, false);

  const hoverCard = $('#olap-hover-card');

  if (intersects.length > 0) {
    const mesh = intersects[0].object;
    if (hoveredCellMesh && hoveredCellMesh !== mesh) {
      resetMeshHighlight(hoveredCellMesh);
    }
    hoveredCellMesh = mesh;
    highlightMesh(mesh);

    if (hoverCard) {
      const d = mesh.userData;
      $('#hover-card-amt').textContent = `£${num(parseFloat(d.revenue || '0'))}`;
      const labels = d.axisLabels || {};
      const order = olapState.axisOrder || ['time', 'geo', 'product'];
      const dimTexts = order.map(a => `${formatAxisName(a)}: ${labels[a] || '—'}`);
      $('#hover-card-dims').textContent = dimTexts.join(' · ');

      let extraText = `Invoices: ${num(d.invoices || 0)} · Qty: ${num(d.quantity || 0)}`;
      if (d.role === 'TOTAL') extraText += ` · [Marginal Total Slab]`;
      $('#hover-card-extra').textContent = extraText;

      hoverCard.style.display = 'block';
      const xPos = Math.min(event.clientX - rect.left + 14, rect.width - 240);
      const yPos = Math.min(event.clientY - rect.top + 14, rect.height - 90);
      hoverCard.style.left = `${xPos}px`;
      hoverCard.style.top = `${yPos}px`;
    }
  } else {
    if (hoveredCellMesh) {
      resetMeshHighlight(hoveredCellMesh);
      hoveredCellMesh = null;
    }
    if (hoverCard) hoverCard.style.display = 'none';
  }
}

function onPointerLeave() {
  if (hoveredCellMesh) {
    resetMeshHighlight(hoveredCellMesh);
    hoveredCellMesh = null;
  }
  const hoverCard = $('#olap-hover-card');
  if (hoverCard) hoverCard.style.display = 'none';
}

function highlightMesh(mesh) {
  if (mesh.userData.edgeLines) {
    mesh.userData.edgeLines.material.color.setHex(0x38bdf8);
    mesh.userData.edgeLines.material.opacity = 1.0;
  }
}

function resetMeshHighlight(mesh) {
  if (mesh.userData.edgeLines) {
    const role = mesh.userData.role;
    const edgeColor = role === 'LIT' ? 0xE2E8F0 : (role === 'TOTAL' ? 0x0f766e : 0x334155);
    mesh.userData.edgeLines.material.color.setHex(edgeColor);
    mesh.userData.edgeLines.material.opacity = role === 'LIT' ? 0.9 : (role === 'TOTAL' ? 0.8 : 0.25);
  }
}

function onCanvasClick(e) {
  if (olapIsDragging) return;

  if (hoveredCellMesh) {
    const d = hoveredCellMesh.userData;
    olapPushState();
    if (d.role === 'TOTAL') {
      olapState.focus = { kind: 'total', axes: d.coords };
    } else {
      olapState.focus = { kind: 'member', axes: d.coords };
    }
    olapRefresh();
  } else {
    olapClearFocus();
  }
}

function onCanvasDoubleClick(e) {
  if (hoveredCellMesh) {
    const d = hoveredCellMesh.userData;
    const timeVal = d.coords?.time;
    if (timeVal && olapState.levels.time !== 'day') {
      olapPushState();
      olapRefresh('drilldown', { axis: 'time', member: timeVal });
    }
  }
}

function updateAxisHud() {
  const order = olapState.axisOrder || ['time', 'geo', 'product'];
  const hx = $('#hud-axis-x');
  const hy = $('#hud-axis-y');
  const hz = $('#hud-axis-z');
  if (hx) hx.textContent = `${formatAxisName(order[0])} (${formatLevelName(order[0], olapState.levels[order[0]])})`;
  if (hy) hy.textContent = `${formatAxisName(order[1])} (${formatLevelName(order[1], olapState.levels[order[1]])})`;
  if (hz) hz.textContent = order.length > 2 ? `${formatAxisName(order[2])} (${formatLevelName(order[2], olapState.levels[order[2]])})` : '—';
}

// ── UI Controls & Operation Toolbar Wiring ───────────────────────────

function showOpControls(op) {
  $$('.olap-ctrl-panel').forEach(p => p.style.display = 'none');
  if (op === 'rollup' || op === 'drilldown') {
    const p = $('#olap-ctrl-hierarchy');
    if (p) p.style.display = 'flex';
    const ddWrap = $('#olap-drilldown-member-wrap');
    if (ddWrap) ddWrap.style.display = op === 'drilldown' ? 'block' : 'none';
  } else if (op === 'slice') {
    const p = $('#olap-ctrl-slice');
    if (p) p.style.display = 'flex';
    populateSliceValues();
  } else if (op === 'dice') {
    const p = $('#olap-ctrl-dice');
    if (p) p.style.display = 'flex';
    populateDiceOptions();
  } else if (op === 'pivot') {
    const p = $('#olap-ctrl-pivot');
    if (p) p.style.display = 'flex';
  } else if (op === 'cube') {
    const p = $('#olap-ctrl-cube');
    if (p) p.style.display = 'flex';
  }
}

function populateSliceValues() {
  const axis = $('#olap-slice-axis')?.value || 'time';
  const sel = $('#olap-slice-value');
  if (!sel || !olapFilterOptions) return;

  sel.innerHTML = '';
  if (axis === 'time') {
    (olapFilterOptions.years || []).forEach(y => {
      sel.innerHTML += `<option value="${esc(y)}">${esc(y)}</option>`;
    });
  } else if (axis === 'geo') {
    (olapFilterOptions.countries || []).slice(0, 30).forEach(c => {
      sel.innerHTML += `<option value="${esc(c)}">${esc(c)}</option>`;
    });
  } else {
    (olapFilterOptions.top_products || []).slice(0, 30).forEach(p => {
      sel.innerHTML += `<option value="${esc(p.stock_code)}">${esc(p.stock_code)} — ${esc((p.description || '').slice(0, 18))}</option>`;
    });
  }
}

function populateDiceOptions() {
  if (!olapFilterOptions) return;
  const sy = $('#olap-dice-years');
  const sc = $('#olap-dice-countries');
  const sp = $('#olap-dice-products');

  if (sy) {
    sy.innerHTML = (olapFilterOptions.years || []).map(y => `<option value="${esc(y)}">${esc(y)}</option>`).join('');
  }
  if (sc) {
    sc.innerHTML = (olapFilterOptions.countries || []).slice(0, 25).map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
  }
  if (sp) {
    sp.innerHTML = (olapFilterOptions.top_products || []).slice(0, 25).map(p =>
      `<option value="${esc(p.stock_code)}">${esc(p.stock_code)} · ${esc((p.description || '').slice(0, 15))}</option>`
    ).join('');
  }
}

async function loadOlapFilters() {
  try {
    const dsId = state.datasetId;
    if (!dsId) return;
    const res = await dsFetch(`${API}/olap/filters?dataset_id=${encodeURIComponent(dsId)}`);
    olapFilterOptions = res;

    const timeGrainSel = $('#olap-sel-time-level');
    if (timeGrainSel && res.years) {
      timeGrainSel.innerHTML = `
        <option value="year" selected>Year (${res.years.length} years)</option>
        <option value="quarter">Quarter (${(res.quarters || []).length} quarters)</option>
        <option value="month">Month (${(res.months || []).length} months)</option>
        <option value="all">All Time (1 grand total)</option>
      `;
    }

    populateSliceValues();
    populateDiceOptions();

    const ddMember = $('#olap-drilldown-member');
    if (ddMember && res.years) {
      ddMember.innerHTML = '<option value="">Select Year…</option>' +
        res.years.map(y => `<option value="${esc(y)}">${esc(y)}</option>`).join('');
    }
  } catch (err) {
    if (isCancelled(err)) return;
    console.error('Failed to load OLAP filters:', err);
  }
}

// ── Master OLAP Initialization ───────────────────────────────────────

function initOLAP() {
  $$('#olap-op-buttons .olap-btn').forEach(btn => {
    btn.onclick = () => {
      const op = btn.dataset.op;
      olapSelectedOp = op;
      $$('#olap-op-buttons .olap-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      showOpControls(op);
    };
  });

  const execHierBtn = $('#olap-btn-exec-hierarchy');
  if (execHierBtn) {
    execHierBtn.onclick = () => {
      olapPushState();
      const axis = $('#olap-hierarchy-axis')?.value || 'time';
      if (olapSelectedOp === 'drilldown') {
        const member = $('#olap-drilldown-member')?.value || null;
        olapRefresh('drilldown', { axis: axis, member: member });
      } else {
        olapRefresh('rollup', { axis: axis });
      }
    };
  }

  const execSliceBtn = $('#olap-btn-exec-slice');
  if (execSliceBtn) {
    execSliceBtn.onclick = () => {
      const axis = $('#olap-slice-axis')?.value || 'time';
      const val = $('#olap-slice-value')?.value;
      if (val) {
        olapPushState();
        olapRefresh('slice', { axis: axis, value: val });
      }
    };
  }

  const sliceAxisSel = $('#olap-slice-axis');
  if (sliceAxisSel) {
    sliceAxisSel.onchange = populateSliceValues;
  }

  const execDiceBtn = $('#olap-btn-exec-dice');
  if (execDiceBtn) {
    execDiceBtn.onclick = () => {
      const sy = $('#olap-dice-years');
      const sc = $('#olap-dice-countries');
      const sp = $('#olap-dice-products');

      const years = Array.from(sy?.selectedOptions || []).map(o => o.value);
      const countries = Array.from(sc?.selectedOptions || []).map(o => o.value);
      const products = Array.from(sp?.selectedOptions || []).map(o => o.value);

      const filters = {};
      if (years.length > 0) filters.time = years;
      if (countries.length > 0) filters.geo = countries;
      if (products.length > 0) filters.product = products;

      olapPushState();
      olapRefresh('dice', { filters: filters });
    };
  }

  const execPivotBtn = $('#olap-btn-exec-pivot');
  if (execPivotBtn) {
    execPivotBtn.onclick = () => {
      const a = $('#olap-pivot-a')?.value || 'time';
      const b = $('#olap-pivot-b')?.value || 'geo';
      olapPushState();

      if (olapCubeGroup) {
        const startRot = olapCubeGroup.rotation.y;
        olapTween = {
          startTime: Date.now(),
          duration: 700,
          updateFn: (ease) => {
            olapCubeGroup.rotation.y = startRot + ease * (Math.PI / 2);
          },
          onComplete: () => {
            olapCubeGroup.rotation.y = 0;
            olapRefresh('pivot', { swap: [a, b] });
          }
        };
      } else {
        olapRefresh('pivot', { swap: [a, b] });
      }
    };
  }

  const execCubeBtn = $('#olap-btn-exec-cube');
  if (execCubeBtn) {
    execCubeBtn.onclick = () => {
      olapPushState();
      olapRefresh('cube');
    };
  }

  const resetBtn = $('#olap-btn-reset');
  if (resetBtn) resetBtn.onclick = olapReset;
  const resetCubeBtn = $('#olap-btn-reset-cube');
  if (resetCubeBtn) resetCubeBtn.onclick = olapReset;
  const vpResetBtn = $('#olap-btn-viewport-reset');
  if (vpResetBtn) vpResetBtn.onclick = olapReset;

  const undoBtn = $('#olap-btn-undo');
  if (undoBtn) undoBtn.onclick = olapUndo;
  const clearFocusBtn = $('#olap-btn-clear-focus');
  if (clearFocusBtn) clearFocusBtn.onclick = olapClearFocus;

  const resetCamBtn = $('#olap-btn-reset-cam');
  if (resetCamBtn) {
    resetCamBtn.onclick = () => {
      if (olapCamera && olapControls) {
        olapCamera.position.set(13, 11, 16);
        olapControls.target.set(0, 0, 0);
        olapControls.update();
      }
    };
  }

  const applyBtn = $('#olap-btn-apply');
  if (applyBtn) {
    applyBtn.onclick = () => {
      olapPushState();
      olapState.levels.time = $('#olap-sel-time-level')?.value || 'year';
      olapState.levels.product = $('#olap-sel-prod-level')?.value || 'product';
      olapState.measure = $('#olap-sel-measure')?.value || 'revenue';
      olapState.scale = $('#olap-sel-scale')?.value || 'linear';
      olapState.topN = parseInt($('#olap-top-n')?.value || '6', 10);
      olapState.hideContext = Boolean($('#olap-chk-hide-context')?.checked);
      olapRefresh();
    };
  }

  const hideCtxChk = $('#olap-chk-hide-context');
  if (hideCtxChk) {
    hideCtxChk.onchange = () => {
      olapState.hideContext = hideCtxChk.checked;
      if (olapLastResponse) renderCubeBlocks(olapLastResponse);
    };
  }

}

async function loadCubeConfig() {
  if (!state.datasetId) return;
  await loadOlapFilters();
  await olapRefresh();
}


// ══════════════════════════════════════════════════════════════════════
// INIT
// ══════════════════════════════════════════════════════════════════════

async function refreshAll() {
  if (!state.datasetId) { setNoDatasetState(); return; }
  await Promise.allSettled([
    loadEDA(),
    loadAudit(),
    loadRFM(),
    loadML(),
    loadBasket(...basketThresholds()),
    loadCubeConfig(),
  ]);
}

async function initApp() {
  try {
    state.config = await api(`${API}/datasets/config`);
  } catch (err) {
    console.error('Could not load ingestion configuration:', err);
  }
  await Promise.all([loadDatasets(), refreshSamplesOffer()]);
  let stored = null;
  try { stored = localStorage.getItem(SELECTED_DATASET_KEY); } catch (_) { stored = null; }
  const ds = stored ? findDataset(stored) : null;
  if (ds && ds.selectable) {
    await selectDataset(ds.dataset_id);
  } else {
    clearSelection(stored && !ds ? 'The previously selected dataset was deleted' : 'No dataset selected');
  }
  if (state.datasets.some(d => d.status === 'processing')) ensureBackgroundPoll();
}

document.addEventListener('DOMContentLoaded', async () => {
  initTabs();
  initDatasetControls();
  initIngestModal();
  initAudit();
  initBasket();
  initOLAP();
  await initApp();
});
