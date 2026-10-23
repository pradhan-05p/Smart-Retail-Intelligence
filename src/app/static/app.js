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

    const activeId = state.datasetId || json.active_dataset_id;
    (json.datasets || []).forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.dataset_id;
      opt.textContent = `${d.name} (${d.dataset_id})`;
      if (d.dataset_id === activeId || (!activeId && d.is_active_for_olap)) {
        opt.selected = true;
        state.datasetId = d.dataset_id;
        state.datasetName = d.name;
        setStatus(d.name);
      }
      sel.appendChild(opt);
    });

    sel.onchange = (e) => {
      if (e.target.value) activateDataset(e.target.value);
    };
  } catch {
    setStatus('No datasets registered');
  }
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
    await api(`${API}/preprocessing/datasets/${id}/activate`, { method: 'POST' });
    setStatus(name);
  } catch (err) {
    console.warn('Dataset activate notification:', err);
    setStatus(name);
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
// INIT
// ══════════════════════════════════════════════════════════════════════

async function refreshAll() {
  await Promise.allSettled([
    loadEDA(),
    loadRFM(),
    loadML(),
    loadBasket()
  ]);
}

document.addEventListener('DOMContentLoaded', async () => {
  initTabs();
  initUpload();
  initBasket();
  await loadDatasets();
  await refreshAll();
});
