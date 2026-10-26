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
// MODULE 7: 3D OLAP Cube Visualizer & Multidimensional Engine (v2)
// ══════════════════════════════════════════════════════════════════════
// Single state object → POST /api/olap/query → render 3D + table + info

let olapScene, olapCamera, olapRenderer, olapControls;
let olapCubeGroup = null;
let olapInstancedMesh = null;
let olapGhostMesh = null;
let olapMeshes = [];         // kept for raycasting against individual meshes
let hoveredMesh = null;
let olapRaycaster, olapPointer;
let olapInitialized = false;
let olapClock = null;
let olapPointerDown = false;
let olapAnimId = null;
let olapIsAnimating = false;
let olapResizeObserver = null;
let olapAbortCtrl = null;    // AbortController for request cancellation
let olapRequestId = 0;       // monotonically increasing to ignore stale responses

// ── OLAP State (single source of truth) ──────────────────────────────
const OLAP_INITIAL_STATE = {
  levels: { time: 'year', geo: 'country', product: 'all' },
  filters: { year: null, quarter: null, month: null, day: null, countries: null, products: null, customers: null },
  axis_order: ['time', 'geo', 'product'],
  measure: 'revenue',
  show_subtotals: false,
  top_n: 6,
  scale: 'sqrt',
};

let olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));
let olapStateHistory = [];   // for undo
let olapLastResponse = null; // cached response
let olapFilterOptions = null; // cached filter options
let olapSelectedOp = 'rollup'; // currently selected operation tab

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
  olapRefresh();
}

function olapReset() {
  olapPushState();
  olapState = JSON.parse(JSON.stringify(OLAP_INITIAL_STATE));

  // Reset UI dropdowns and controls
  const selMeasure = $('#olap-sel-measure');
  if (selMeasure) selMeasure.value = 'revenue';
  const selScale = $('#olap-sel-scale');
  if (selScale) selScale.value = 'sqrt';
  const topN = $('#olap-top-n');
  if (topN) topN.value = '6';
  const hierAxis = $('#olap-hierarchy-axis');
  if (hierAxis) hierAxis.value = 'time';

  // Reset operation toolbar tabs back to Roll-Up
  $$('#olap-op-buttons .olap-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.op === 'rollup');
  });
  olapSelectedOp = 'rollup';
  showOpControls('rollup');

  // Reset 3D Camera & Controls to default viewpoint
  if (olapCamera && olapControls) {
    olapCamera.position.set(12, 10, 15);
    olapControls.target.set(0, 0, 0);
    olapControls.update();
  }

  const undoBtn = $('#olap-btn-undo');
  if (undoBtn) undoBtn.disabled = olapStateHistory.length === 0;

  const pill = $('#cube-status-pill');
  if (pill) {
    pill.textContent = 'Resetting to complete rolled-up cube…';
    pill.className = 'badge badge-green';
  }

  olapRefresh();
}

// ── Helpers ──────────────────────────────────────────────────────────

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
  const parts = olapState.axis_order.map(a => {
    const level = olapState.levels[a];
    let text = `${formatAxisName(a)}: ${formatLevelName(a, level)}`;
    // Show active filters
    if (a === 'time') {
      if (olapState.filters.year) text += ` (${olapState.filters.year.join(',')})`;
      if (olapState.filters.quarter) text += ` Q${olapState.filters.quarter.join(',')}`;
      if (olapState.filters.month) text += ` M${olapState.filters.month.join(',')}`;
    }
    if (a === 'geo' && olapState.filters.countries) text += ` (${olapState.filters.countries.join(', ')})`;
    if (a === 'product' && olapState.filters.products) text += ` (${olapState.filters.products.length} selected)`;
    return text;
  });
  el.textContent = parts.join(' | ');
  if (olapState.show_subtotals) el.textContent += ' | CUBE subtotals ON';
}

function updateAxisHud() {
  const order = olapState.axis_order;
  const hX = $('#hud-axis-x'), hY = $('#hud-axis-y'), hZ = $('#hud-axis-z');
  if (hX) hX.textContent = `${formatAxisName(order[0])} (${formatLevelName(order[0], olapState.levels[order[0]])})`;
  if (hY && order.length > 1) hY.textContent = `${formatAxisName(order[1])} (${formatLevelName(order[1], olapState.levels[order[1]])})`;
  if (hZ && order.length > 2) hZ.textContent = `${formatAxisName(order[2])} (${formatLevelName(order[2], olapState.levels[order[2]])})`;
}

function showOpControls(op) {
  const panels = ['olap-ctrl-hierarchy', 'olap-ctrl-slice', 'olap-ctrl-dice', 'olap-ctrl-pivot', 'olap-ctrl-cube'];
  panels.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });

  let show = null;
  if (op === 'rollup' || op === 'drilldown') show = 'olap-ctrl-hierarchy';
  else if (op === 'slice') show = 'olap-ctrl-slice';
  else if (op === 'dice') show = 'olap-ctrl-dice';
  else if (op === 'pivot') show = 'olap-ctrl-pivot';
  else if (op === 'cube') show = 'olap-ctrl-cube';

  if (show) {
    const el = document.getElementById(show);
    if (el) el.style.display = 'flex';
  }

  // Show/hide drill-down member selector
  const memberWrap = document.getElementById('olap-drilldown-member-wrap');
  if (memberWrap) memberWrap.style.display = (op === 'drilldown') ? 'block' : 'none';

  // Update hierarchy hint
  const hint = $('#olap-hierarchy-hint');
  if (hint) {
    if (op === 'rollup') {
      const axis = $('#olap-hierarchy-axis')?.value || 'time';
      const level = olapState.levels[axis];
      const hierarchy = { time: ['day','month','quarter','year','all'], geo: ['country','all'], product: ['product','all'] };
      const h = hierarchy[axis] || [];
      const idx = h.indexOf(level);
      hint.textContent = idx >= 0 && idx + 1 < h.length ? `${level} → ${h[idx+1]}` : `Already at top (${level})`;
    } else if (op === 'drilldown') {
      const axis = $('#olap-hierarchy-axis')?.value || 'time';
      const level = olapState.levels[axis];
      const hierarchy = { time: ['all','year','quarter','month','day'], geo: ['all','country'], product: ['all','product'] };
      const h = hierarchy[axis] || [];
      const idx = h.indexOf(level);
      hint.textContent = idx >= 0 && idx + 1 < h.length ? `${level} → ${h[idx+1]}` : `Already at bottom (${level})`;
    } else {
      hint.textContent = '';
    }
  }

  // Populate drill-down member dropdown from last response
  if (op === 'drilldown' && olapLastResponse) {
    const axis = $('#olap-hierarchy-axis')?.value || 'time';
    const members = (olapLastResponse.axes || {})[axis] || [];
    const sel = $('#olap-drilldown-member');
    if (sel) {
      sel.innerHTML = '<option value="">All (expand all)</option>' +
        members.filter(m => m.key !== '__ALL__' && m.key !== '__OTHER__')
          .map(m => `<option value="${esc(m.key)}">${esc(m.label)}</option>`).join('');
    }
  }

  // Populate slice value dropdown
  if (op === 'slice' && olapLastResponse) {
    populateSliceValues();
  }

  // Update CUBE status badge
  const cubeStatus = $('#olap-cube-status');
  if (cubeStatus) {
    cubeStatus.style.display = olapState.show_subtotals ? 'inline-block' : 'none';
    cubeStatus.textContent = olapState.show_subtotals ? 'Subtotals ON' : 'Subtotals OFF';
  }
}

function populateSliceValues() {
  const axis = $('#olap-slice-axis')?.value || 'time';
  const members = (olapLastResponse?.axes || {})[axis] || [];
  const sel = $('#olap-slice-value');
  if (sel) {
    sel.innerHTML = '<option value="">Select…</option>' +
      members.filter(m => m.key !== '__ALL__' && m.key !== '__OTHER__')
        .map(m => `<option value="${esc(m.key)}">${esc(m.label)}</option>`).join('');
  }
}

// ── Init ─────────────────────────────────────────────────────────────

function initOLAP() {
  // Operation toggle buttons
  $$('#olap-op-buttons .olap-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('#olap-op-buttons .olap-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      olapSelectedOp = btn.dataset.op;
      showOpControls(olapSelectedOp);
    });
  });

  // Hierarchy axis change → update hint
  const hierarchyAxis = $('#olap-hierarchy-axis');
  if (hierarchyAxis) {
    hierarchyAxis.addEventListener('change', () => showOpControls(olapSelectedOp));
  }

  // Slice axis change → update value dropdown
  const sliceAxis = $('#olap-slice-axis');
  if (sliceAxis) {
    sliceAxis.addEventListener('change', () => populateSliceValues());
  }

  // Execute hierarchy (rollup/drilldown)
  const btnHierarchy = $('#olap-btn-exec-hierarchy');
  if (btnHierarchy) {
    btnHierarchy.addEventListener('click', () => {
      const axis = $('#olap-hierarchy-axis')?.value || 'time';
      olapPushState();
      if (olapSelectedOp === 'rollup') {
        executeOperation('rollup', { axis });
      } else {
        const member = $('#olap-drilldown-member')?.value || null;
        executeOperation('drilldown', { axis, member });
      }
    });
  }

  // Execute slice
  const btnSlice = $('#olap-btn-exec-slice');
  if (btnSlice) {
    btnSlice.addEventListener('click', () => {
      const axis = $('#olap-slice-axis')?.value || 'time';
      const value = $('#olap-slice-value')?.value;
      if (!value) return;
      olapPushState();
      executeOperation('slice', { axis, value });
    });
  }

  // Execute dice
  const btnDice = $('#olap-btn-exec-dice');
  if (btnDice) {
    btnDice.addEventListener('click', () => {
      const years = Array.from($('#olap-dice-years')?.selectedOptions || []).map(o => parseInt(o.value));
      const countries = Array.from($('#olap-dice-countries')?.selectedOptions || []).map(o => o.value);
      const products = Array.from($('#olap-dice-products')?.selectedOptions || []).map(o => o.value);
      const filters = {};
      if (years.length > 0) filters.years = years;
      if (countries.length > 0) filters.countries = countries;
      if (products.length > 0) filters.products = products;
      olapPushState();
      executeOperation('dice', { filters });
    });
  }

  // Execute pivot
  const btnPivot = $('#olap-btn-exec-pivot');
  if (btnPivot) {
    btnPivot.addEventListener('click', () => {
      const a = $('#olap-pivot-a')?.value;
      const b = $('#olap-pivot-b')?.value;
      if (a === b) return;
      olapPushState();
      executeOperation('pivot', { swap: [a, b] });
    });
  }

  // Execute CUBE toggle
  const btnCube = $('#olap-btn-exec-cube');
  if (btnCube) {
    btnCube.addEventListener('click', () => {
      olapPushState();
      executeOperation('cube', {});
    });
  }

  // Undo
  const btnUndo = $('#olap-btn-undo');
  if (btnUndo) btnUndo.addEventListener('click', olapUndo);

  // Reset Cube buttons
  ['#olap-btn-reset', '#olap-btn-reset-cube', '#olap-btn-viewport-reset'].forEach(sel => {
    const btn = $(sel);
    if (btn) btn.addEventListener('click', olapReset);
  });

  // Apply (update cube with current measure/scale/topN)
  const btnApply = $('#olap-btn-apply');
  if (btnApply) {
    btnApply.addEventListener('click', () => {
      olapState.measure = $('#olap-sel-measure')?.value || 'revenue';
      olapState.scale = $('#olap-sel-scale')?.value || 'sqrt';
      olapState.top_n = parseInt($('#olap-top-n')?.value || '6', 10);
      olapRefresh();
    });
  }

  // Reset Camera
  const btnResetCam = $('#olap-btn-reset-cam');
  if (btnResetCam) {
    btnResetCam.addEventListener('click', () => {
      if (olapCamera && olapControls) {
        olapCamera.position.set(12, 10, 15);
        olapControls.target.set(0, 0, 0);
        olapControls.update();
      }
    });
  }

  showOpControls('rollup');
}

// ── Operation Execution ──────────────────────────────────────────────

async function executeOperation(operation, params) {
  const pill = $('#cube-status-pill');
  if (pill) { pill.textContent = `Applying ${operation}…`; pill.className = 'badge badge-green'; }

  try {
    const body = {
      state: olapState,
      operation: operation,
      params: params || {}
    };

    // Cancel previous request
    if (olapAbortCtrl) olapAbortCtrl.abort();
    olapAbortCtrl = new AbortController();
    const reqId = ++olapRequestId;

    const overlay = $('#olap-loading-overlay');
    if (overlay) overlay.style.display = 'flex';

    const res = await fetch(`${API}/olap/operate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: olapAbortCtrl.signal,
    });

    if (reqId !== olapRequestId) return; // stale

    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (reqId !== olapRequestId) return; // stale

    // Update state from response
    if (data.state) {
      olapState = data.state;
    }

    olapLastResponse = data;
    updateUI(data, operation);

    if (overlay) overlay.style.display = 'none';
  } catch (err) {
    if (err.name === 'AbortError') return;
    console.error('OLAP operation error:', err);
    if (pill) { pill.textContent = `Error: ${err.message}`; pill.className = 'badge badge-rose'; }
    const overlay = $('#olap-loading-overlay');
    if (overlay) overlay.style.display = 'none';
  }
}

async function olapRefresh() {
  const pill = $('#cube-status-pill');
  if (pill) { pill.textContent = 'Querying…'; pill.className = 'badge badge-green'; }

  try {
    if (olapAbortCtrl) olapAbortCtrl.abort();
    olapAbortCtrl = new AbortController();
    const reqId = ++olapRequestId;

    const overlay = $('#olap-loading-overlay');
    if (overlay) overlay.style.display = 'flex';

    const res = await fetch(`${API}/olap/query`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: olapState }),
      signal: olapAbortCtrl.signal,
    });

    if (reqId !== olapRequestId) return;

    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (reqId !== olapRequestId) return;

    if (data.state) olapState = data.state;
    olapLastResponse = data;
    updateUI(data, null);

    if (overlay) overlay.style.display = 'none';
  } catch (err) {
    if (err.name === 'AbortError') return;
    console.error('OLAP refresh error:', err);
    if (pill) { pill.textContent = `Error: ${err.message}`; pill.className = 'badge badge-rose'; }
    const overlay = $('#olap-loading-overlay');
    if (overlay) overlay.style.display = 'none';
  }
}

// ── UI Update (after query) ──────────────────────────────────────────

function updateUI(data, operation) {
  const totals = data.totals || {};
  const cells = data.cells || [];
  const axes = data.axes || {};
  const meta = data.meta || {};

  // KPIs
  if ($('#olap-kpi-revenue')) $('#olap-kpi-revenue').textContent = money(parseFloat(totals.grand_total || '0'));
  if ($('#olap-kpi-invoices')) $('#olap-kpi-invoices').textContent = num(totals.grand_total_invoices || 0);
  const activeCells = cells.filter(c => !c.is_empty).length;
  if ($('#olap-kpi-cells')) $('#olap-kpi-cells').textContent = `${activeCells} / ${cells.length}`;
  if ($('#olap-kpi-op')) $('#olap-kpi-op').textContent = operation ? operation.toUpperCase() : 'QUERY';
  if ($('#olap-kpi-records-sub')) $('#olap-kpi-records-sub').textContent = `${meta.elapsed_ms || 0}ms · ${meta.engine || ''}`;

  // Banner
  if ($('#olap-banner-status')) $('#olap-banner-status').textContent = meta.op || 'Ready';

  // Breadcrumb
  updateBreadcrumb();
  updateAxisHud();

  // Pill
  const pill = $('#cube-status-pill');
  if (pill) {
    pill.textContent = `${activeCells} active cells (${(meta.elapsed_ms || 0).toFixed(0)}ms)`;
    pill.className = 'badge badge-green';
  }

  // Legend max label
  const legendMax = $('#legend-max-label');
  if (legendMax) {
    const measureNames = { revenue: 'Revenue', quantity: 'Quantity', invoices: 'Invoices' };
    legendMax.textContent = `Max ${measureNames[olapState.measure] || 'Revenue'}`;
  }

  // Info panel
  if ($('#olap-info-text')) $('#olap-info-text').textContent = meta.op || '';
  if ($('#olap-sql-display')) $('#olap-sql-display').textContent = data.sql || '-- No SQL generated';
  if ($('#olap-engine-badge')) $('#olap-engine-badge').textContent = meta.engine || 'engine';

  // Metric sub
  const measureNames = { revenue: 'Revenue (£)', quantity: 'Quantity (units)', invoices: 'Invoices (count)' };
  if ($('#olap-kpi-metric-sub')) $('#olap-kpi-metric-sub').textContent = measureNames[olapState.measure] || 'Revenue (£)';

  // Table
  renderOlapTable(data);

  // 3D Cube
  if (olapInitialized) {
    renderCubeBlocks(data);
  }

  // Update operation controls
  showOpControls(olapSelectedOp);
}

// ── Render 2D Table ──────────────────────────────────────────────────

function renderOlapTable(data) {
  const tbody = $('#tbody-olap-records');
  const thead = $('#olap-table-head');
  if (!tbody) return;

  const cells = data.cells || [];
  const axes = data.axes || {};
  const order = olapState.axis_order;

  // Dynamic table headers
  if (thead) {
    const axisHeaders = order.map(a => `<th>${esc(formatAxisName(a))}</th>`).join('');
    thead.innerHTML = `<tr>${axisHeaders}<th>Revenue (£)</th><th>Quantity</th><th>Invoices</th></tr>`;
  }

  // Filter out empty cells for the table, show non-empty first
  const visibleCells = cells
    .filter(c => !c.is_empty)
    .sort((a, b) => parseFloat(b.revenue || '0') - parseFloat(a.revenue || '0'));

  if ($('#olap-records-badge')) $('#olap-records-badge').textContent = `${visibleCells.length} rows`;
  if ($('#olap-table-title')) {
    const opName = olapSelectedOp ? olapSelectedOp.toUpperCase() : 'QUERY';
    $('#olap-table-title').textContent = `${opName} Results`;
  }

  if (visibleCells.length === 0) {
    tbody.innerHTML = `<tr><td colspan="${order.length + 3}" class="center placeholder">No data matching filters.</td></tr>`;
    return;
  }

  // Build label lookups
  const labelLookups = {};
  for (const a of order) {
    labelLookups[a] = {};
    for (const item of (axes[a] || [])) {
      labelLookups[a][item.key] = item.label;
    }
  }

  const totalRev = visibleCells.reduce((s, c) => s + parseFloat(c.revenue || '0'), 0);

  tbody.innerHTML = visibleCells.map(c => {
    const coords = c.coords || {};
    const isGrouping = c.grouping && Object.values(c.grouping).some(v => v === 1);
    const rowStyle = isGrouping ? 'background:rgba(170,215,212,0.15);font-weight:600;' : '';

    const axisCells = order.map(a => {
      const key = coords[a] || '';
      const label = labelLookups[a]?.[key] || key;
      const isAll = key === '__ALL__';
      return `<td style="${isAll ? 'font-style:italic;color:var(--emerald-700);' : 'font-weight:600;'}">${esc(label)}</td>`;
    }).join('');

    const rev = parseFloat(c.revenue || '0');
    const share = totalRev > 0 ? ((rev / totalRev) * 100).toFixed(1) : '0.0';

    return `<tr style="${rowStyle}">
      ${axisCells}
      <td>${money(rev)}</td>
      <td>${num(c.quantity || 0)}</td>
      <td>${num(c.invoices || 0)}</td>
    </tr>`;
  }).join('');
}

// ── Three.js Viewport ────────────────────────────────────────────────

function makeTextSprite(message, color, bgColor) {
  if (typeof THREE === 'undefined') return { position: { set: () => {} } };
  const canvas = document.createElement('canvas');
  canvas.width = 384;
  canvas.height = 96;
  const ctx = canvas.getContext('2d');
  if (!ctx) return new THREE.Group();

  ctx.fillStyle = bgColor || 'rgba(15, 23, 42, 0.9)';
  if (ctx.roundRect) { ctx.roundRect(4, 4, 376, 88, 16); } else { ctx.rect(4, 4, 376, 88); }
  ctx.fill();
  ctx.strokeStyle = color || '#34d399';
  ctx.lineWidth = 4;
  ctx.stroke();

  ctx.font = 'bold 30px "Outfit", sans-serif';
  ctx.fillStyle = '#ffffff';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  const maxWidth = 360;
  const text = message.length > 28 ? message.substring(0, 26) + '…' : message;
  ctx.fillText(text, 192, 48, maxWidth);

  const texture = new THREE.CanvasTexture(canvas);
  texture.minFilter = THREE.LinearFilter;
  const spriteMat = new THREE.SpriteMaterial({ map: texture, transparent: true, depthWrite: false });
  const sprite = new THREE.Sprite(spriteMat);
  sprite.scale.set(3.8, 0.95, 1);
  return sprite;
}

function startOlapAnimation() {
  if (olapIsAnimating) return;
  olapIsAnimating = true;
  animateOlap();
}

function stopOlapAnimation() {
  olapIsAnimating = false;
  if (olapAnimId) {
    cancelAnimationFrame(olapAnimId);
    olapAnimId = null;
  }
}

function onOlapTabActive() {
  setTimeout(() => {
    if (!olapInitialized) {
      initThreeViewport();
    } else {
      handleOlapResize();
    }
    startOlapAnimation();
    if (olapLastResponse && (!olapMeshes || olapMeshes.length === 0)) {
      renderCubeBlocks(olapLastResponse);
    }
  }, 60);
}

function initThreeViewport() {
  const host = $('#olap-canvas-host');
  if (!host) return;

  if (typeof THREE === 'undefined') {
    host.innerHTML = `<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;color:#94a3b8;text-align:center;padding:2rem;">
      <p style="font-weight:600;color:#34d399;margin-bottom:0.5rem">Three.js Loading…</p>
      <p style="font-size:0.85rem">The OLAP table below is fully available.</p>
    </div>`;
    return;
  }

  const width = Math.max(host.clientWidth || 0, host.parentElement?.clientWidth || 0, 500);
  const height = Math.max(host.clientHeight || 0, 440);

  olapClock = new THREE.Clock();
  olapScene = new THREE.Scene();
  olapScene.background = new THREE.Color(0x061e1b);

  olapCamera = new THREE.PerspectiveCamera(50, width / height, 0.1, 1000);
  olapCamera.position.set(12, 10, 15);

  olapRenderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  olapRenderer.setSize(width, height);
  olapRenderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  host.innerHTML = '';
  host.appendChild(olapRenderer.domElement);

  if (typeof THREE.OrbitControls !== 'undefined') {
    olapControls = new THREE.OrbitControls(olapCamera, olapRenderer.domElement);
    olapControls.enableDamping = true;
    olapControls.dampingFactor = 0.08;
    olapControls.target.set(0, 0, 0);
  }

  // Lighting
  olapScene.add(new THREE.AmbientLight(0xffffff, 0.7));
  const dirLight = new THREE.DirectionalLight(0xffffff, 0.9);
  dirLight.position.set(15, 20, 10);
  olapScene.add(dirLight);
  const fillLight = new THREE.DirectionalLight(0x10b981, 0.3);
  fillLight.position.set(-10, -15, -10);
  olapScene.add(fillLight);

  // Floor grid
  const grid = new THREE.GridHelper(18, 18, 0x059669, 0x0f2e28);
  grid.position.y = -6.5;
  olapScene.add(grid);

  olapCubeGroup = new THREE.Group();
  olapScene.add(olapCubeGroup);

  // Raycasting
  olapRaycaster = new THREE.Raycaster();
  olapPointer = new THREE.Vector2();

  host.addEventListener('pointermove', onOlapPointerMove);
  host.addEventListener('pointerleave', onOlapPointerLeave);
  host.addEventListener('pointerdown', () => { olapPointerDown = true; });
  window.addEventListener('pointerup', () => { olapPointerDown = false; });
  host.addEventListener('click', onOlapCanvasClick);
  window.addEventListener('resize', handleOlapResize);

  if (window.ResizeObserver && host.parentElement) {
    if (olapResizeObserver) olapResizeObserver.disconnect();
    olapResizeObserver = new ResizeObserver(() => handleOlapResize());
    olapResizeObserver.observe(host.parentElement);
  }

  olapInitialized = true;
  updateAxisHud();
  startOlapAnimation();

  if (olapLastResponse) renderCubeBlocks(olapLastResponse);
}

function handleOlapResize() {
  const host = $('#olap-canvas-host');
  if (!host || !olapCamera || !olapRenderer) return;
  const w = host.clientWidth || host.parentElement?.clientWidth;
  const h = host.clientHeight || host.parentElement?.clientHeight;
  if (!w || !h || w <= 0 || h <= 0) return;
  olapCamera.aspect = w / h;
  olapCamera.updateProjectionMatrix();
  olapRenderer.setSize(w, h);
}

function animateOlap() {
  if (!olapIsAnimating) return;
  olapAnimId = requestAnimationFrame(animateOlap);
  const delta = olapClock ? Math.min(olapClock.getDelta(), 0.1) : 0.016;
  const time = olapClock ? olapClock.getElapsedTime() : Date.now() * 0.001;

  if (olapControls) olapControls.update();

  // NO idle rotation — it fights with OrbitControls

  // Smooth entrance animation for meshes
  if (olapMeshes && olapMeshes.length > 0) {
    for (let i = 0; i < olapMeshes.length; i++) {
      const m = olapMeshes[i];
      if (!m.userData) continue;

      if (m.userData.elapsed < m.userData.spawnDelay) {
        m.userData.elapsed += delta;
      } else {
        const diff = m.userData.targetScale - m.scale.x;
        if (Math.abs(diff) > 0.003) {
          const s = m.scale.x + diff * Math.min(1, delta * 8);
          m.scale.set(s, s, s);
        } else if (m.scale.x !== m.userData.targetScale) {
          m.scale.set(m.userData.targetScale, m.userData.targetScale, m.userData.targetScale);
        }
      }

      // Subtle breathing on active cells
      if (!m.userData.is_empty && m !== hoveredMesh && m.material && m.material.emissive) {
        const pulse = Math.sin(time * 2.0 + i * 0.15) * 0.04;
        m.material.emissiveIntensity = Math.max(0.05, m.userData.baseEmissive + pulse);
      }
    }
  }

  if (olapRenderer && olapScene && olapCamera) {
    olapRenderer.render(olapScene, olapCamera);
  }
}

function onOlapPointerMove(event) {
  const host = $('#olap-canvas-host');
  const card = $('#olap-hover-card');
  if (!host || !olapCamera || !olapRaycaster) return;

  const rect = host.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  olapPointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  olapPointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;

  olapRaycaster.setFromCamera(olapPointer, olapCamera);
  const intersects = olapRaycaster.intersectObjects(olapMeshes);

  if (intersects.length > 0) {
    const hit = intersects[0].object;
    if (hoveredMesh !== hit) {
      if (hoveredMesh && hoveredMesh.userData?.origMaterial) {
        hoveredMesh.material = hoveredMesh.userData.origMaterial;
      }
      hoveredMesh = hit;
      if (hit.userData?.highlightMaterial) {
        hoveredMesh.material = hit.userData.highlightMaterial;
      }
    }

    if (card && hit.userData) {
      card.style.display = 'block';
      const left = Math.min(event.clientX - rect.left + 15, rect.width - 260);
      const top = Math.min(event.clientY - rect.top + 15, rect.height - 90);
      card.style.left = `${Math.max(10, left)}px`;
      card.style.top = `${Math.max(10, top)}px`;

      const ud = hit.userData;
      const isEmp = Boolean(ud.is_empty);
      const rev = parseFloat(ud.revenue || '0');

      const measure = olapState.measure;
      let amtText;
      if (isEmp) {
        amtText = 'No transactions (ghost cell)';
      } else if (measure === 'revenue') {
        amtText = money(rev);
      } else if (measure === 'quantity') {
        amtText = `${num(ud.quantity || 0)} units`;
      } else {
        amtText = `${num(ud.invoices || 0)} invoices`;
      }
      $('#hover-card-amt').textContent = amtText;

      const order = olapState.axis_order;
      const dimParts = order.map(a => {
        const label = ud.axisLabels?.[a] || ud.coords?.[a] || '?';
        return `${formatAxisName(a)}: ${label}`;
      });
      $('#hover-card-dims').textContent = dimParts.join(' · ');

      const extra = $('#hover-card-extra');
      if (extra && !isEmp) {
        extra.textContent = `Rev: ${money(rev)} | Qty: ${num(ud.quantity)} | Inv: ${num(ud.invoices)}`;
      } else if (extra) {
        extra.textContent = '';
      }
    }
  } else {
    onOlapPointerLeave();
  }
}

function onOlapPointerLeave() {
  if (hoveredMesh && hoveredMesh.userData?.origMaterial) {
    hoveredMesh.material = hoveredMesh.userData.origMaterial;
    hoveredMesh = null;
  }
  const card = $('#olap-hover-card');
  if (card) card.style.display = 'none';
}

function onOlapCanvasClick(event) {
  const host = $('#olap-canvas-host');
  if (!host || !olapRaycaster || !olapCamera) return;

  if (event) {
    const rect = host.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      olapPointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      olapPointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
    }
  }

  olapRaycaster.setFromCamera(olapPointer, olapCamera);
  const intersects = olapRaycaster.intersectObjects(olapMeshes);
  if (intersects.length > 0) {
    const hit = intersects[0].object;
    const ud = hit.userData;
    const pill = $('#cube-status-pill');
    if (pill && ud) {
      const order = olapState.axis_order;
      const dimParts = order.map(a => `${formatAxisName(a)}=${ud.axisLabels?.[a] || ud.coords?.[a] || '?'}`);
      pill.textContent = `Selected: ${dimParts.join(', ')} | Rev: ${money(parseFloat(ud.revenue || '0'))}`;
    }
  }
}

// ── Render 3D Blocks ─────────────────────────────────────────────────

function renderCubeBlocks(data) {
  if (!olapCubeGroup || typeof THREE === 'undefined') return;

  // Clear existing
  while (olapCubeGroup.children.length > 0) {
    const obj = olapCubeGroup.children[0];
    if (obj.userData) {
      if (obj.userData.origMaterial) obj.userData.origMaterial.dispose();
      if (obj.userData.highlightMaterial) obj.userData.highlightMaterial.dispose();
    }
    if (obj.material) {
      if (Array.isArray(obj.material)) {
        obj.material.forEach(m => { if (m.map) m.map.dispose(); m.dispose(); });
      } else {
        if (obj.material.map) obj.material.map.dispose();
        obj.material.dispose();
      }
    }
    if (obj.geometry) obj.geometry.dispose();
    olapCubeGroup.remove(obj);
  }
  olapMeshes = [];
  hoveredMesh = null;

  const cells = data.cells || [];
  const axes = data.axes || {};
  const order = olapState.axis_order;
  const measure = olapState.measure;
  const scale = olapState.scale;

  // Build coordinate maps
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
  const cellSpacing = 12 / largestAxis;
  const cellSize = cellSpacing * 0.72;

  // Get measure values for scaling
  const measureValues = cells.map(c => {
    if (c.is_empty) return 0;
    if (measure === 'revenue') return parseFloat(c.revenue || '0');
    if (measure === 'quantity') return c.quantity || 0;
    return c.invoices || 0;
  });
  const maxVal = Math.max(...measureValues, 1);

  function scaleValue(v) {
    if (v <= 0) return 0;
    if (scale === 'sqrt') return Math.sqrt(v / maxVal);
    if (scale === 'log') return Math.log1p(v) / Math.log1p(maxVal);
    return v / maxVal; // linear
  }

  const halfX = (xSize * cellSpacing) / 2;
  const halfY = (ySize * cellSpacing) / 2;
  const halfZ = (zSize * cellSpacing) / 2;
  const origin = new THREE.Vector3(-halfX - 1.2, -halfY - 1.2, -halfZ - 1.2);

  // ── Axis Arrows & Labels ──────────────────────────────────────────
  const axisColors = [0xef4444, 0x10b981, 0x06b6d4];
  const axisLabelColors = [['#fca5a5', 'rgba(239,68,68,0.35)'], ['#6ee7b7', 'rgba(16,185,129,0.35)'], ['#7dd3fc', 'rgba(6,182,212,0.35)']];
  const dirs = [new THREE.Vector3(1,0,0), new THREE.Vector3(0,1,0), new THREE.Vector3(0,0,1)];
  const lengths = [Math.max(6, halfX*2+2.5), Math.max(6, halfY*2+2.5), Math.max(6, halfZ*2+2.5)];
  const offsets = [
    new THREE.Vector3(lengths[0]+2.4, 0, 0),
    new THREE.Vector3(0, lengths[1]+2.2, 0),
    new THREE.Vector3(0, 0, lengths[2]+2.4),
  ];

  for (let i = 0; i < Math.min(3, order.length); i++) {
    const arrow = new THREE.ArrowHelper(dirs[i], origin, lengths[i], axisColors[i], 0.8, 0.4);
    olapCubeGroup.add(arrow);
    const axisName = order[i];
    const level = olapState.levels[axisName];
    const labelText = `${['X','Y','Z'][i]}: ${formatAxisName(axisName)} (${formatLevelName(axisName, level)})`;
    const label = makeTextSprite(labelText, axisLabelColors[i][0], axisLabelColors[i][1]);
    label.position.set(origin.x + offsets[i].x, origin.y + offsets[i].y, origin.z + offsets[i].z);
    olapCubeGroup.add(label);
  }

  // ── Block Meshes ──────────────────────────────────────────────────
  const baseGeo = new THREE.BoxGeometry(cellSize, cellSize, cellSize);

  // Shared highlight material
  const sharedHighlightMat = new THREE.MeshStandardMaterial({
    color: 0xf59e0b, emissive: 0xd97706, emissiveIntensity: 0.7,
    transparent: false, opacity: 1
  });

  cells.forEach((cell, idx) => {
    const coords = cell.coords || {};
    const xKey = coords[order[0]] || '';
    const yKey = coords[order[1]] || '';
    const zKey = order.length > 2 ? (coords[order[2]] || '') : '';

    const xIdx = axisCoordMaps[order[0]]?.[xKey] ?? 0;
    const yIdx = axisCoordMaps[order[1]]?.[yKey] ?? 0;
    const zIdx = order.length > 2 ? (axisCoordMaps[order[2]]?.[zKey] ?? 0) : 0;

    const xPos = (xIdx - (xSize - 1) / 2) * cellSpacing;
    const yPos = (yIdx - (ySize - 1) / 2) * cellSpacing;
    const zPos = (zIdx - (zSize - 1) / 2) * cellSpacing;

    const val = measureValues[idx] || 0;
    const intensity = scaleValue(val);
    const isEmpty = Boolean(cell.is_empty);
    const isGrouping = cell.grouping && Object.values(cell.grouping).some(v => v === 1);

    // Color
    let hue, sat, light, targetOpacity, emissiveColor;
    if (isEmpty) {
      hue = 200; sat = 15; light = 14; targetOpacity = 0.1;
      emissiveColor = 0x021a14;
    } else if (isGrouping) {
      hue = 170; sat = 40; light = Math.round(50 + intensity * 20); targetOpacity = 0.85;
      emissiveColor = 0x0d9488; // teal for subtotals
    } else {
      hue = 158; sat = 80; light = Math.round(34 + intensity * 36); targetOpacity = 0.92;
      emissiveColor = 0x059669;
    }

    const baseEmissive = isEmpty ? 0.03 : (isGrouping ? 0.3 : (0.12 + intensity * 0.4));
    const origMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(`hsl(${hue}, ${sat}%, ${light}%)`),
      transparent: true,
      opacity: targetOpacity,
      emissive: new THREE.Color(emissiveColor),
      emissiveIntensity: baseEmissive,
      depthWrite: !isEmpty, // ghost cells don't write depth
    });

    const mesh = new THREE.Mesh(baseGeo, origMat);
    mesh.position.set(xPos, yPos, zPos);
    mesh.scale.set(0.001, 0.001, 0.001);

    const targetScale = isEmpty ? 0.3 : 1.0;

    mesh.userData = {
      ...cell,
      axisLabels: {
        [order[0]]: axisLabelMaps[order[0]]?.[xKey] || xKey,
        [order[1]]: axisLabelMaps[order[1]]?.[yKey] || yKey,
      },
      origMaterial: origMat,
      highlightMaterial: sharedHighlightMat,
      targetScale: targetScale,
      baseEmissive: baseEmissive,
      spawnDelay: (xIdx + yIdx + zIdx) * 0.025,
      elapsed: 0
    };
    if (order.length > 2) {
      mesh.userData.axisLabels[order[2]] = axisLabelMaps[order[2]]?.[zKey] || zKey;
    }

    olapCubeGroup.add(mesh);
    olapMeshes.push(mesh);
  });

  // Bounding wireframe
  const boundGeo = new THREE.BoxGeometry(xSize * cellSpacing, ySize * cellSpacing, zSize * cellSpacing);
  const edgesGeo = new THREE.EdgesGeometry(boundGeo);
  const edgeLine = new THREE.LineSegments(edgesGeo, new THREE.LineBasicMaterial({
    color: 0x10b981, transparent: true, opacity: 0.3
  }));
  olapCubeGroup.add(edgeLine);
}

// ── Load Filters ─────────────────────────────────────────────────────

async function loadOlapFilters() {
  try {
    const data = await api(`${API}/olap/filters`);
    olapFilterOptions = data;

    // Populate dice controls
    const yearsEl = $('#olap-dice-years');
    if (yearsEl && data.years) {
      yearsEl.innerHTML = data.years.map(y => `<option value="${y}">${y}</option>`).join('');
    }
    const countriesEl = $('#olap-dice-countries');
    if (countriesEl && data.countries) {
      countriesEl.innerHTML = data.countries.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
    }
    const productsEl = $('#olap-dice-products');
    if (productsEl && data.products) {
      productsEl.innerHTML = data.products.slice(0, 50).map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join('');
    }

    // Banner
    const banner = $('#olap-banner-status');
    if (banner) banner.textContent = `${data.countries?.length || 0} countries · ${data.years?.length || 0} years · Ready`;

  } catch (err) {
    console.warn('Failed to load OLAP filters:', err);
  }
}

// ── Legacy Config Loader (for initial load) ──────────────────────────

async function loadCubeConfig() {
  await loadOlapFilters();
  await olapRefresh();
}

async function load3DCube() {
  // Now handled by olapRefresh()
}

async function loadOlapAnalytics() {
  // Now handled by olapRefresh()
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

