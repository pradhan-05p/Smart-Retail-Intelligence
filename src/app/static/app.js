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
 *  7. OLAP      – lives in /static/olap/ (window.OlapApp); this file only tells it which
 *                 dataset is selected and whether its tab is visible.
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
  if (window.OlapApp) OlapApp.setVisible(paneId === 'pane-olap');
}

function initTabs() {
  $$('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => activateTab(btn.dataset.tab));
  });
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
}

function resetDatasetRequests() {
  state.generation += 1;
  if (state.abort) state.abort.abort();
  state.abort = new AbortController();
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
  setLoadingState();
  await refreshAll();
}

function clearSelection(message) {
  resetDatasetRequests();
  state.datasetId = null;
  try { localStorage.removeItem(SELECTED_DATASET_KEY); } catch (_) { /* storage unavailable */ }
  const sel = $('#dataset-select');
  if (sel) sel.value = '';
  if (window.OlapApp) OlapApp.setDataset(null);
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
  ['#basket-trans', '#basket-rules', '#basket-lift'].forEach(id => set(id, '…'));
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
// MODULE 7: 3D OLAP cube — see /static/olap/ (OlapCore, OlapStore, OlapScene, OlapApp)
// ══════════════════════════════════════════════════════════════════════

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
    window.OlapApp ? OlapApp.setDataset(state.datasetId) : null,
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
  if (window.OlapApp) OlapApp.init({ api, apiBase: API });
  await initApp();
});
