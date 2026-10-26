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

// ── State ────────────────────────────────────────────────────────────
const state = { datasetId: null, datasetName: null };

// ── Helpers ──────────────────────────────────────────────────────────
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

function esc(s) {
  if (!s) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function money(v) {
  if (v == null || isNaN(v)) return '—';
  return '£' + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function num(v) { return v != null ? Number(v).toLocaleString() : '—'; }

async function api(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return res.json();
}

function q(params) {
  const p = { ...(params || {}) };
  if (state.datasetId) p.dataset_id = state.datasetId;
  const s = new URLSearchParams(p).toString();
  return s ? '?' + s : '';
}

// ── Tab System ───────────────────────────────────────────────────────
function initTabs() {
  $$('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('.tab-btn').forEach(b => b.classList.remove('active'));
      $$('.tab-pane').forEach(p => p.classList.remove('active'));
      btn.classList.add('active');
      const pane = document.getElementById(btn.dataset.tab);
      if (pane) pane.classList.add('active');
      if (btn.dataset.tab === 'pane-olap') {
        onOlapTabActive();
      } else {
        stopOlapAnimation();
      }
    });
  });
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Datasets
// ══════════════════════════════════════════════════════════════════════

async function loadDatasets() {
  try {
    const json = await api(`${API}/preprocessing/datasets`);
    const sel = $('#dataset-select');
    if (!sel) return;
    sel.innerHTML = '<option value="">Select dataset…</option>';

    const datasets = json.datasets || [];
    if (datasets.length === 0) {
      state.datasetId = null;
      state.datasetName = null;
      setStatus('No datasets registered');
      return;
    }

    let foundActive = false;
    const targetId = state.datasetId || json.active_dataset_id;

    datasets.forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.dataset_id;
      opt.textContent = `${d.name} (${d.dataset_id})`;
      if (d.dataset_id === targetId || (!targetId && d.is_active_for_olap)) {
        opt.selected = true;
        state.datasetId = d.dataset_id;
        state.datasetName = d.name;
        setStatus(d.name);
        foundActive = true;
      }
      sel.appendChild(opt);
    });

    if (!foundActive && datasets.length > 0) {
      sel.options[1].selected = true;
      state.datasetId = datasets[0].dataset_id;
      state.datasetName = datasets[0].name;
      setStatus(datasets[0].name);
    }

    sel.onchange = (e) => {
      if (e.target.value) activateDataset(e.target.value);
    };
  } catch (err) {
    console.error('loadDatasets error:', err);
    setStatus('No datasets registered');
  }
}

function initDatasetControls() {
  const btnRemove = $('#btn-remove-dataset');
  if (!btnRemove) return;

  btnRemove.addEventListener('click', async () => {
    const sel = $('#dataset-select');
    const dsId = sel?.value || state.datasetId;
    if (!dsId) {
      alert('Please select a dataset from the dropdown to remove.');
      return;
    }

    const selectedOption = sel ? sel.options[sel.selectedIndex] : null;
    const dsLabel = selectedOption ? selectedOption.textContent : dsId;

    if (!confirm(`Are you sure you want to remove "${dsLabel}" from the dataset list?`)) {
      return;
    }

    btnRemove.disabled = true;
    const originalContent = btnRemove.innerHTML;
    btnRemove.innerHTML = `
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" class="spin"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>
      Removing…
    `;

    try {
      await api(`${API}/preprocessing/datasets/${encodeURIComponent(dsId)}`, {
        method: 'DELETE',
      });

      if (state.datasetId === dsId) {
        state.datasetId = null;
        state.datasetName = null;
      }

      await loadDatasets();

      if (state.datasetId) {
        await refreshAll();
      } else {
        setStatus('No dataset active');
      }
    } catch (err) {
      console.error('Failed to remove dataset:', err);
      alert(`Could not remove dataset: ${err.message || 'Server error'}`);
    } finally {
      btnRemove.disabled = false;
      btnRemove.innerHTML = originalContent;
    }
  });
}


function setLoadingState() {
  $('#kpi-revenue').textContent = '…';
  $('#kpi-units').textContent = '…';
  $('#kpi-orders').textContent = '…';
  $('#kpi-aov').textContent = '…';
  $('#kpi-customers').textContent = '…';
  $('#kpi-products').textContent = '…';
  $('#date-range').textContent = 'Updating analytics…';

  const tbTrends = $('#tbody-trends');
  if (tbTrends) tbTrends.innerHTML = '<tr><td colspan="5" class="center placeholder">Loading trends…</td></tr>';
  const tbProds = $('#tbody-products');
  if (tbProds) tbProds.innerHTML = '<tr><td colspan="4" class="center placeholder">Loading products…</td></tr>';
  const tbGeo = $('#tbody-geo');
  if (tbGeo) tbGeo.innerHTML = '<tr><td colspan="3" class="center placeholder">Loading geography…</td></tr>';
  const tbSeason = $('#tbody-season');
  if (tbSeason) tbSeason.innerHTML = '<tr><td colspan="3" class="center placeholder">Loading seasonality…</td></tr>';
  const custDist = $('#customer-dist');
  if (custDist) custDist.innerHTML = '<p class="placeholder">Analyzing customer distribution…</p>';

  const rfmGrid = $('#rfm-grid');
  if (rfmGrid) rfmGrid.innerHTML = '<p class="placeholder" style="padding:1rem">Segmenting customers…</p>';
  const tbRfm = $('#tbody-rfm');
  if (tbRfm) tbRfm.innerHTML = '<tr><td colspan="5" class="center placeholder">Loading customer segments…</td></tr>';

  const ml = $('#ml-container');
  if (ml) ml.innerHTML = '<p class="placeholder" style="padding:1rem">Evaluating repeat purchase ML models…</p>';

  const bTrans = $('#basket-trans');
  if (bTrans) bTrans.textContent = '…';
  const bRules = $('#basket-rules');
  if (bRules) bRules.textContent = '…';
  const bLift = $('#basket-lift');
  if (bLift) bLift.textContent = '…';

  const tbRules = $('#tbody-rules');
  if (tbRules) tbRules.innerHTML = '<tr><td colspan="5" class="center placeholder">Mining association rules…</td></tr>';
  const bList = $('#bundles-list');
  if (bList) bList.innerHTML = '<p class="placeholder">Analyzing co-purchased bundles…</p>';
  const recDiv = $('#rec-results');
  if (recDiv) recDiv.innerHTML = '<p class="placeholder">Search above to find co-purchased companion items.</p>';

  // OLAP reset
  const olapCells = $('#olap-kpi-cells');
  if (olapCells) olapCells.textContent = '…';
  const olapAct = $('#olap-kpi-active');
  if (olapAct) olapAct.textContent = '…';
  const olapRev = $('#olap-kpi-revenue');
  if (olapRev) olapRev.textContent = '…';
  const olapBanner = $('#olap-banner-status');
  if (olapBanner) olapBanner.textContent = 'Loading cube metadata…';
  const tbOlap = $('#tbody-olap-records');
  if (tbOlap) tbOlap.innerHTML = '<tr><td colspan="4" class="center placeholder">Computing aggregations…</td></tr>';

  // Audit reset
  if ($('#audit-dataset-name')) $('#audit-dataset-name').textContent = 'Updating…';
  if ($('#audit-kpi-raw')) $('#audit-kpi-raw').textContent = '…';
  if ($('#audit-kpi-clean')) $('#audit-kpi-clean').textContent = '…';
  if ($('#audit-kpi-removed')) $('#audit-kpi-removed').textContent = '…';
  if ($('#audit-kpi-retention')) $('#audit-kpi-retention').textContent = '…';
  const tbAuditOverview = $('#tbody-audit-overview');
  if (tbAuditOverview) tbAuditOverview.innerHTML = '<tr><td colspan="4" class="center placeholder">Loading cleaning metrics…</td></tr>';
  const tbAuditSteps = $('#tbody-audit-steps');
  if (tbAuditSteps) tbAuditSteps.innerHTML = '<tr><td colspan="6" class="center placeholder">Loading transformation pipeline details…</td></tr>';
}

async function activateDataset(id) {
  if (!id) return;
  state.datasetId = id;
  const sel = $('#dataset-select');
  const selectedOpt = sel ? sel.options[sel.selectedIndex] : null;
  const name = selectedOpt ? selectedOpt.textContent : id;
  setStatus(`Loading ${name}…`);
  setLoadingState();

  try {
    const res = await api(`${API}/preprocessing/datasets/${id}/activate`, { method: 'POST' });
    if (res.status === 'success' || res.dataset_id) {
      setStatus(name);
    } else {
      setStatus(name);
    }
  } catch (err) {
    console.error('Dataset activation error:', err);
    setStatus(`Error activating: ${err.message || 'Check dataset registration'}`);
  }
  await refreshAll();
}

function setStatus(name) {
  const el = $('#status-text');
  if (el) el.textContent = name || 'No dataset active';
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Upload
// ══════════════════════════════════════════════════════════════════════

let uploadFile = null;

function initUpload() {
  const openBtn = $('#btn-upload');
  const closeBtn = $('#btn-modal-close');
  const bg = $('#modal-bg');
  const zone = $('#dropzone');
  const input = $('#file-input');
  const submit = $('#btn-upload-submit');

  if (openBtn && bg) openBtn.onclick = () => bg.classList.add('open');
  if (closeBtn && bg) closeBtn.onclick = () => bg.classList.remove('open');
  if (bg) bg.addEventListener('click', e => { if (e.target === bg) bg.classList.remove('open'); });

  if (zone && input) {
    zone.onclick = (e) => { if (e.target !== input) input.click(); };
    input.onclick = (e) => { e.stopPropagation(); input.value = ''; };
    zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('dragover'); });
    zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
    zone.addEventListener('drop', e => {
      e.preventDefault();
      zone.classList.remove('dragover');
      if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; pickFile(input.files[0]); }
    });
    input.addEventListener('change', () => { if (input.files.length) pickFile(input.files[0]); });
  }

  if (submit) submit.onclick = doUpload;
}

function pickFile(f) {
  uploadFile = f;
  const label = $('#file-label');
  if (label) label.textContent = `Selected: ${f.name} (${(f.size / 1024).toFixed(1)} KB)`;
  const btn = $('#btn-upload-submit');
  if (btn) btn.disabled = false;
}

async function doUpload() {
  if (!uploadFile) return;
  const btn = $('#btn-upload-submit');
  const status = $('#upload-status');

  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> Processing…';
  status.innerHTML = '<p class="placeholder">Uploading, inferring schema, cleaning…</p>';

  const fd = new FormData();
  fd.append('file', uploadFile);

  try {
    const json = await api(`${API}/datasets/universal-upload`, { method: 'POST', body: fd });

    const rows = json.summary_metrics?.cleaned_rows ?? json.data_preview?.row_count ?? '—';
    status.innerHTML = `<div class="banner" style="margin-top:.5rem">Dataset "${esc(json.dataset_id)}" cleaned — ${num(rows)} rows. Activating…</div>`;

    if (json.dataset_id) {
      await loadDatasets();
      await activateDataset(json.dataset_id);
    }

    setTimeout(() => {
      $('#modal-bg').classList.remove('open');
      btn.disabled = false;
      btn.textContent = 'Upload & Clean Dataset';
      uploadFile = null;
      $('#file-label').textContent = 'No file selected';
      status.innerHTML = '';
    }, 1200);

  } catch (err) {
    status.innerHTML = `<p style="color:#991b1b;font-size:.82rem;margin-top:.5rem">Error: ${esc(err.message)}</p>`;
    btn.disabled = false;
    btn.textContent = 'Upload & Clean Dataset';
  }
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
    const kpi = await api(`${API}/analytics/eda/overview${query}`);
    const d = kpi.data;
    $('#kpi-revenue').textContent = money(d.total_revenue);
    $('#kpi-units').textContent = num(d.total_units_sold);
    $('#kpi-orders').textContent = num(d.total_transactions);
    $('#kpi-aov').textContent = money(d.average_order_value);
    $('#kpi-customers').textContent = d.has_customer_tracking ? num(d.total_unique_customers) : 'POS / Guest';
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
        badge.textContent = 'Cleaned & Validated';
        badge.className = 'badge badge-green';
      } else {
        badge.textContent = 'POS Mode (Guest Fallback)';
        badge.className = 'badge badge-amber';
      }
    }
  } catch (err) {
    console.error('KPI error:', err);
    $('#kpi-revenue').textContent = '—';
    $('#date-range').textContent = 'Dataset loaded';
  }

  // 2. Trends
  try {
    const trends = await api(`${API}/analytics/eda/trends${query}`);
    renderTrends(trends.data?.monthly_trends || []);
  } catch (err) {
    renderTrends([]);
  }

  // 3. Products
  try {
    const prods = await api(`${API}/analytics/eda/products${qProd}`);
    const items = (prods.data?.top_products_by_revenue?.length)
      ? prods.data.top_products_by_revenue
      : (prods.data?.top_products_by_volume || []);
    renderProducts(items);
  } catch (err) {
    renderProducts([]);
  }

  // 4. Geography
  try {
    const geo = await api(`${API}/analytics/eda/geography${qGeo}`);
    renderGeo(geo.data?.geography_breakdown || []);
  } catch (err) {
    renderGeo([]);
  }

  // 5. Seasonality
  try {
    const season = await api(`${API}/analytics/eda/seasonality${query}`);
    $('#peak-day').textContent = season.data?.peak_shopping_day || '—';
    $('#peak-hour').textContent = season.data?.peak_shopping_hour || '—';
    renderSeason(season.data?.day_of_week_distribution || []);
  } catch (err) {
    renderSeason([]);
  }

  // 6. Customer distribution
  try {
    const cust = await api(`${API}/analytics/eda/customer-distribution${query}`);
    renderCustDist(cust.data || { available: false, reason: 'Distribution unavailable' });
  } catch (err) {
    renderCustDist({ available: false, reason: 'Distribution unavailable' });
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
    const json = await api(`${API}/analytics/rfm/segments${q({ k: 4 })}`);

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
    console.error('RFM error:', err);
  }
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Repeat Purchase ML (Phase 4)
// ══════════════════════════════════════════════════════════════════════

async function loadML() {
  const el = $('#ml-container');
  if (!el) return;

  try {
    const json = await api(`${API}/analytics/repeat-purchase/train`, {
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
        Temporal Split: Features up to <strong>${d.window_metadata.cutoff_date}</strong> · Forward 30-day repurchase rate: <strong>${d.window_metadata.repurchase_rate_pct}%</strong>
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
                <td><strong>${f.feature}</strong></td>
                <td><span class="badge badge-green">${f.importance_pct}%</span></td>
              </tr>`).join('')}
            </tbody>
          </table></div>
          <p style="margin-top:.6rem;font-size:.78rem;color:var(--text-secondary)">${esc(d.academic_interpretation)}</p>
        </div></div>
      </div>
    `;
  } catch (err) {
    console.error('ML error:', err);
  }
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Market Basket (Phase 5)
// ══════════════════════════════════════════════════════════════════════

function initBasket() {
  const mineBtn = $('#btn-mine');
  if (mineBtn) mineBtn.onclick = () => {
    const s = parseFloat($('#inp-support')?.value) / 100 || 0.02;
    const c = parseFloat($('#inp-confidence')?.value) / 100 || 0.30;
    loadBasket(s, c);
  };

  const recBtn = $('#btn-rec');
  if (recBtn) recBtn.onclick = searchRec;
}

async function loadBasket(minSup = 0.02, minConf = 0.30) {
  const tb = $('#tbody-rules');
  if (!tb) return;
  tb.innerHTML = '<tr><td colspan="5" class="center placeholder">Mining with Apriori…</td></tr>';

  try {
    const json = await api(`${API}/analytics/basket/mine`, {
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
  if (!query) return;

  div.innerHTML = '<p class="placeholder">Searching…</p>';
  try {
    const dsQ = state.datasetId ? `&dataset_id=${state.datasetId}` : '';
    const json = await api(`${API}/analytics/basket/recommend?product_query=${encodeURIComponent(query)}&top_n=5${dsQ}`);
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
    console.error('Rec error:', err);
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
  dataset_id: 'online_retail_ii',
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
  const currentDs = olapState.dataset_id || state.datasetId || 'online_retail_ii';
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
    parts.push(`[Slice: ${formatAxisName(olapState.focus.axis)} = ${olapState.focus.value}]`);
  } else if (olapState.focus.kind === 'dice') {
    parts.push(`[Dice: Multi-Axis Sub-Cube]`);
  } else if (olapState.focus.kind === 'drilldown') {
    parts.push(`[Drill-Down: ${olapState.focus.value}]`);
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

    if (thisReqId !== olapRequestId) return;

    olapLastResponse = res;
    if (res.state) {
      olapState = res.state;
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
    if (err.name === 'AbortError') return;
    console.error('OLAP Query failed:', err);
    if (pill) {
      pill.textContent = 'Error';
      pill.className = 'badge badge-rose';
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
      msg = `<strong>SLICE:</strong> Fixed dimension <em>${formatAxisName(olapState.focus.axis)} = ${olapState.focus.value}</em>. Extracted 2D coordinate plane.`;
    } else if (op === 'dice') {
      msg = `<strong>DICE:</strong> Multi-axis range filter applied. Bounded sub-cube highlighted with crisp edge frame.`;
    } else if (op === 'pivot') {
      msg = `<strong>PIVOT:</strong> Reordered axis sequence to [${(olapState.axisOrder || []).join(' → ')}]. Zero data change.`;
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
  if (olapIsAnimating) return;
  olapIsAnimating = true;

  function renderLoop() {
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
      sel.innerHTML += `<option value="${y}">${y}</option>`;
    });
  } else if (axis === 'geo') {
    (olapFilterOptions.countries || []).slice(0, 30).forEach(c => {
      sel.innerHTML += `<option value="${c}">${c}</option>`;
    });
  } else {
    (olapFilterOptions.top_products || []).slice(0, 30).forEach(p => {
      sel.innerHTML += `<option value="${p.stock_code}">${p.stock_code} — ${p.description.slice(0, 18)}</option>`;
    });
  }
}

function populateDiceOptions() {
  if (!olapFilterOptions) return;
  const sy = $('#olap-dice-years');
  const sc = $('#olap-dice-countries');
  const sp = $('#olap-dice-products');

  if (sy) {
    sy.innerHTML = (olapFilterOptions.years || []).map(y => `<option value="${y}">${y}</option>`).join('');
  }
  if (sc) {
    sc.innerHTML = (olapFilterOptions.countries || []).slice(0, 25).map(c => `<option value="${c}">${c}</option>`).join('');
  }
  if (sp) {
    sp.innerHTML = (olapFilterOptions.top_products || []).slice(0, 25).map(p =>
      `<option value="${p.stock_code}">${p.stock_code} · ${p.description.slice(0, 15)}</option>`
    ).join('');
  }
}

async function loadOlapFilters() {
  try {
    const dsId = olapState.dataset_id || state.datasetId || 'online_retail_ii';
    const res = await api(`${API}/olap/filters?dataset_id=${encodeURIComponent(dsId)}`);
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
        res.years.map(y => `<option value="${y}">${y}</option>`).join('');
    }
  } catch (err) {
    console.error('Failed to load OLAP filters:', err);
  }
}

// ── CSV Upload & 50-Line Preview Engine ──────────────────────────────

function initOlapCSVUpload() {
  const openBtn = $('#olap-btn-open-upload');
  const emptyUploadBtn = $('#olap-btn-empty-upload');
  const modal = $('#modal-olap-upload');
  const closeBtn = $('#olap-modal-close');
  const cancelBtn = $('#olap-btn-cancel-upload');
  const dropZone = $('#olap-drop-zone');
  const filePicker = $('#olap-file-picker');
  const buildBtn = $('#olap-btn-build-warehouse');

  let selectedFile = null;

  function openModal() {
    if (modal) modal.style.display = 'flex';
  }
  function closeModal() {
    if (modal) modal.style.display = 'none';
    selectedFile = null;
    $('#olap-upload-preview-section').style.display = 'none';
    $('#olap-val-summary-card').style.display = 'none';
    $('#olap-upload-progress-wrap').style.display = 'none';
  }

  if (openBtn) openBtn.onclick = openModal;
  if (emptyUploadBtn) emptyUploadBtn.onclick = openModal;
  if (closeBtn) closeBtn.onclick = closeModal;
  if (cancelBtn) cancelBtn.onclick = closeModal;

  if (dropZone && filePicker) {
    dropZone.onclick = () => filePicker.click();
    dropZone.ondragover = (e) => { e.preventDefault(); dropZone.style.background = '#f0fdf4'; };
    dropZone.ondragleave = () => { dropZone.style.background = 'var(--slate-50)'; };
    dropZone.ondrop = (e) => {
      e.preventDefault();
      dropZone.style.background = 'var(--slate-50)';
      if (e.dataTransfer.files.length > 0) handleFile(e.dataTransfer.files[0]);
    };
    filePicker.onchange = () => {
      if (filePicker.files.length > 0) handleFile(filePicker.files[0]);
    };
  }

  function handleFile(file) {
    if (!file.name.toLowerCase().endsWith('.csv')) {
      alert('Please select a valid CSV file.');
      return;
    }
    selectedFile = file;
    $('#olap-preview-filename').textContent = `${file.name} (${num(file.size)} bytes)`;

    const reader = new FileReader();
    const slice = file.slice(0, 65536);
    reader.onload = (e) => {
      const text = e.target.result;
      const lines = text.split(/\r\n|\n/).filter(l => l.trim()).slice(0, 51);
      if (lines.length > 0) {
        const header = lines[0].split(',').map(h => h.trim().replace(/^"|"$/g, ''));
        const rows = lines.slice(1).map(l => l.split(',').map(c => c.trim().replace(/^"|"$/g, '')));

        const previewTable = $('#olap-preview-table');
        if (previewTable) {
          previewTable.innerHTML = `
            <thead><tr>${header.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead>
            <tbody>${rows.map(r => `<tr>${r.map(c => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody>
          `;
        }
        $('#olap-upload-preview-section').style.display = 'block';
      }
    };
    reader.readAsText(slice);
  }

  if (buildBtn) {
    buildBtn.onclick = async () => {
      if (!selectedFile) return;

      const progressWrap = $('#olap-upload-progress-wrap');
      const progressBar = $('#olap-progress-bar');
      const progressStatus = $('#olap-progress-status');
      const progressPct = $('#olap-progress-pct');
      const valCard = $('#olap-val-summary-card');

      if (progressWrap) progressWrap.style.display = 'block';
      if (progressBar) progressBar.style.width = '30%';
      if (progressPct) progressPct.textContent = '30%';
      if (progressStatus) progressStatus.textContent = 'Streaming CSV to server…';

      try {
        const formData = new FormData();
        formData.append('file', selectedFile);
        formData.append('dataset_name', selectedFile.name);
        formData.append('apply_cleaning_rules', $('#olap-chk-apply-cleaning')?.checked ? 'true' : 'false');
        formData.append('set_as_active', 'true');

        if (progressBar) progressBar.style.width = '65%';
        if (progressPct) progressPct.textContent = '65%';
        if (progressStatus) progressStatus.textContent = 'Building DuckDB Star Schema & Surrogate Keys…';

        const res = await api(`${API}/olap/upload-csv`, {
          method: 'POST',
          body: formData,
        });

        if (progressBar) progressBar.style.width = '100%';
        if (progressPct) progressPct.textContent = '100%';
        if (progressStatus) progressStatus.textContent = 'Warehouse Ready!';

        const vr = res.validation_report;
        if (valCard && vr) {
          valCard.style.display = 'block';
          $('#val-rows-loaded').textContent = num(vr.rows_loaded);
          $('#val-invoices').textContent = num(vr.metrics.invoices_count);
          $('#val-revenue').textContent = `£${vr.metrics.total_revenue}`;
          $('#val-countries').textContent = num(vr.metrics.countries_count);
          $('#val-products').textContent = num(vr.metrics.products_count);
          $('#val-customers').textContent = num(vr.metrics.customers_count);

          const w = vr.data_quality_warnings || {};
          $('#val-warnings').textContent = `Quality Audit: ${num(w.cancellations)} cancellations, ${num(w.non_positive_quantity)} non-pos qty, ${num(w.missing_customer_id)} missing customer IDs.`;
        }

        olapState.dataset_id = res.dataset_id;
        state.datasetId = res.dataset_id;
        await loadDatasets();
        await loadOlapFilters();
        await olapRefresh();

        setTimeout(() => closeModal(), 1800);
      } catch (err) {
        alert(`Warehouse build error: ${err.message}`);
        if (progressStatus) progressStatus.textContent = 'Build failed.';
      }
    };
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

  initOlapCSVUpload();
}

async function loadCubeConfig() {
  await loadOlapFilters();
  await olapRefresh();
}

async function load3DCube() {
  // Handled by olapRefresh()
}

async function loadOlapAnalytics() {
  // Handled by olapRefresh()
}

// ══════════════════════════════════════════════════════════════════════
// MODULE: Data Quality & Preprocessing Audit (Phase 3)
// ══════════════════════════════════════════════════════════════════════

async function loadAudit() {
  const tbodyOverview = $('#tbody-audit-overview');
  const tbodySteps = $('#tbody-audit-steps');
  if (!tbodyOverview && !tbodySteps) return;

  try {
    const params = state.datasetId ? { dataset_id: state.datasetId } : {};
    const res = await api(`${API}/preprocessing/audit${q(params)}`);

    if ($('#audit-dataset-name')) {
      $('#audit-dataset-name').textContent = res.dataset_name || res.dataset_id || 'Active Dataset';
    }

    const kpis = res.kpis || {};
    if ($('#audit-kpi-raw')) $('#audit-kpi-raw').textContent = num(kpis.raw_records);
    if ($('#audit-kpi-clean')) $('#audit-kpi-clean').textContent = num(kpis.cleaned_records);
    if ($('#audit-kpi-removed')) $('#audit-kpi-removed').textContent = num(kpis.removed_records);
    if ($('#audit-kpi-retention')) $('#audit-kpi-retention').textContent = `${kpis.retention_rate_pct || 100}%`;

    const retentionPct = Math.min(Math.max(kpis.retention_rate_pct || 0, 0), 100);
    if ($('#audit-progress-bar')) $('#audit-progress-bar').style.width = `${retentionPct}%`;
    if ($('#audit-retention-text')) $('#audit-retention-text').textContent = `${retentionPct}% Retained (${num(kpis.removed_records)} pruned)`;

    // Quality stats
    const qImp = res.quality_improvements || {};
    if ($('#audit-missing-stat')) $('#audit-missing-stat').textContent = `${qImp.missing_value_reduction_pct || 100}% Handled`;
    if ($('#audit-dup-stat')) $('#audit-dup-stat').textContent = `${qImp.duplicate_reduction_pct || 100}% Deduplicated`;
    if ($('#audit-invalid-stat')) $('#audit-invalid-stat').textContent = `${qImp.invalid_record_reduction_pct || 100}% Pruned`;
    if ($('#audit-outlier-stat')) $('#audit-outlier-stat').textContent = qImp.outlier_retention_policy || 'Non-destructive IQR';

    // Overview table
    const ov = res.overview || {};
    const metricLabels = {
      total_records: 'Total Records',
      total_columns: 'Total Columns / Dimensions',
      missing_values: 'Missing Values / Imputations',
      duplicate_records: 'Duplicate Records',
      invalid_records: 'Invalid Records (Cancels/Prices/Qty)',
      unique_customers: 'Unique Customers',
      unique_products: 'Unique Products / SKUs',
      date_range: 'Temporal Date Range'
    };

    if (tbodyOverview) {
      tbodyOverview.innerHTML = Object.entries(ov).map(([key, val]) => {
        const label = metricLabels[key] || key.replace(/_/g, ' ');
        const beforeVal = typeof val.before === 'number' ? num(val.before) : (val.before ?? 'N/A');
        const afterVal = typeof val.after === 'number' ? num(val.after) : (val.after ?? 'N/A');
        const changeVal = val.change ?? 'Verified';
        return `
          <tr>
            <td style="font-weight:600">${esc(label)}</td>
            <td>${esc(String(beforeVal))}</td>
            <td style="font-weight:600;color:var(--emerald-700)">${esc(String(afterVal))}</td>
            <td><span class="badge badge-green">${esc(String(changeVal))}</span></td>
          </tr>
        `;
      }).join('');
    }

    // Transformation breakdown table
    const steps = res.transformation_steps || [];
    if ($('#audit-steps-badge')) $('#audit-steps-badge').textContent = `${steps.length} Pipeline Steps`;

    if (tbodySteps) {
      tbodySteps.innerHTML = steps.map(s => `
        <tr>
          <td style="font-weight:700;color:var(--emerald-800)">#${s.step}</td>
          <td style="font-weight:600">${esc(s.operation)}</td>
          <td>${num(s.rows_before)}</td>
          <td>${s.rows_removed > 0 ? `<span class="badge badge-amber">-${num(s.rows_removed)}</span>` : '<span class="badge badge-slate">0</span>'}</td>
          <td style="font-weight:600;color:var(--emerald-700)">${num(s.rows_after)}</td>
          <td style="font-size:.78rem;color:var(--text-secondary)">${esc(s.impact)}</td>
        </tr>
      `).join('');
    }
  } catch (err) {
    console.error('loadAudit error:', err);
    if (tbodyOverview) tbodyOverview.innerHTML = `<tr><td colspan="4" class="center placeholder" style="color:var(--rose-600)">Audit report error: ${esc(err.message)}</td></tr>`;
    if (tbodySteps) tbodySteps.innerHTML = `<tr><td colspan="6" class="center placeholder" style="color:var(--rose-600)">Failed to load transformation log.</td></tr>`;
  }
}

// ══════════════════════════════════════════════════════════════════════
// INIT
// ══════════════════════════════════════════════════════════════════════

async function refreshAll() {
  await Promise.allSettled([
    loadEDA(),
    loadAudit(),
    loadRFM(),
    loadML(),
    loadBasket(),
    loadCubeConfig(),
    load3DCube(),
    loadOlapAnalytics()
  ]);
}

document.addEventListener('DOMContentLoaded', async () => {
  initTabs();
  initUpload();
  initDatasetControls();
  initBasket();
  initOLAP();
  await loadDatasets();
  await refreshAll();
});

