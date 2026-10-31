/**
 * OLAP tab: controls, 2D table, diagnostics and the glue between the store and the renderer.
 *
 * All analytical numbers shown here come from the API response (cells, table, totals,
 * integrity checks); this module formats them and never derives totals itself.
 * Data-derived text is always inserted with textContent.
 */
(function (root) {
  'use strict';

  const Core = root.OlapCore;
  const AXES = Core.AXES;
  const TITLES = Core.AXIS_TITLES;
  const LEVEL_TITLES = { all: 'All', year: 'Year', quarter: 'Quarter', month: 'Month', day: 'Day', country: 'Country', product: 'Product' };
  const OPS = ['rollup', 'drilldown', 'slice', 'dice', 'pivot', 'cube'];

  let store = null;
  let renderer = null;
  let els = null;
  let deps = null;
  let visible = false;
  let lastRendered = { state: null, result: null };
  const ui = { op: 'rollup', customerResults: [], customerPick: new Set(), searchTimer: null, searchSeq: 0 };

  // ── tiny DOM helpers ───────────────────────────────────────────────────────

  const $ = (sel) => document.querySelector(sel);
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else el.setAttribute(k, v === true ? '' : String(v));
    }
    for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
    return el;
  }
  function clear(el) { while (el && el.firstChild) el.removeChild(el.firstChild); return el; }
  function option(value, label, selected, disabled) {
    const o = h('option', { value }, label);
    if (selected) o.selected = true;
    if (disabled) o.disabled = true;
    return o;
  }

  // Currency symbol only if the backend's /olap/meta supplies one; otherwise plain numbers.
  const currency = () => { const s = store && store.getState(); return (s && s.meta && s.meta.currency_symbol) || ''; };
  const money = v => Core.formatMoney(v, currency());
  const measureText = (measure, m) => Core.formatMeasure(measure, m, currency());
  function memberRef(m) { return { level: m.level, key: m.key }; }
  function members(result, axis) { return result.axes[axis].members.filter(m => m.kind === 'member'); }
  function levelText(ax) {
    return ax.collapsed ? 'All' : ax.levels.map(l => LEVEL_TITLES[l] || l).join(' + ');
  }

  // ── init ───────────────────────────────────────────────────────────────────

  function init(options) {
    deps = options;
    els = {
      empty: $('#olap-empty-state'), workspace: $('#olap-workspace'),
      alert: $('#olap-alert'), live: $('#olap-live'), opButtons: $('#olap-op-buttons'), opPanel: $('#olap-op-panel'),
      undo: $('#olap-undo'), redo: $('#olap-redo'), reset: $('#olap-reset'), resetView: $('#olap-reset-view'),
      clearFocus: $('#olap-clear-focus'), measure: $('#olap-measure'), size: $('#olap-size-mode'),
      hideContext: $('#olap-hide-context'), topN: { time: $('#olap-topn-time'), geo: $('#olap-topn-geo'), product: $('#olap-topn-product') },
      topNApply: $('#olap-topn-apply'), customerSearch: $('#olap-customer-search'), customerResults: $('#olap-customer-results'),
      customerApply: $('#olap-customer-apply'), customerChips: $('#olap-customer-chips'), customerNote: $('#olap-customer-note'),
      breadcrumb: $('#olap-breadcrumb'), kpis: $('#olap-kpis'), viewport: $('#olap-viewport'), canvasHost: $('#olap-canvas-host'),
      labels: $('#olap-labels'), tooltip: $('#olap-tooltip'), legend: $('#olap-legend'), loading: $('#olap-loading'),
      fallback: $('#olap-webgl-fallback'), tableCaption: $('#olap-table-caption'), table: $('#olap-table'),
      tableNote: $('#olap-table-note'), integrity: $('#olap-integrity'), integrityBadge: $('#olap-integrity-badge'),
      operation: $('#olap-operation'), sql: $('#olap-sql'), notes: $('#olap-notes'), axisSummary: $('#olap-axis-summary'),
    };
    if (!els.workspace) return;

    renderer = new root.OlapScene.CubeRenderer(els.canvasHost, els.labels, {
      onHover: showTooltip,
      onClick: inst => store.dispatch({ op: 'focus_cell', cell: { ...inst.cell.coords } }),
      onEmptyClick: () => { const s = store.getState(); if (s.state && s.state.focus) store.dispatch({ op: 'clear_focus' }); },
      onContextLost: () => { els.fallback.hidden = false; els.fallback.textContent = 'The 3D view lost its WebGL context. The table shows the same data; reload the page to restore the cube.'; },
    });
    if (!renderer.init()) {
      els.fallback.hidden = false;
      els.fallback.textContent = '3D view unavailable: WebGL could not be initialised in this browser. The table and diagnostics show the same results.';
    }
    renderer.setVisible(visible);

    store = root.OlapStore.createStore({
      api: deps.apiBase,
      fetchJson: (url, opts) => deps.api(url, {
        method: opts.method, signal: opts.signal,
        headers: opts.body ? { 'Content-Type': 'application/json' } : undefined, body: opts.body,
      }),
      onListenerError: err => console.error('OLAP render error:', err),
    });
    store.subscribe(onStoreChange);

    OPS.forEach(op => {
      const b = els.opButtons.querySelector(`[data-op="${op}"]`);
      if (b) b.addEventListener('click', () => { ui.op = op; renderControls(store.getState()); });
    });
    els.undo.addEventListener('click', () => store.undo());
    els.redo.addEventListener('click', () => store.redo());
    els.reset.addEventListener('click', () => store.dispatch({ op: 'reset' }));
    els.resetView.addEventListener('click', () => renderer.fitView());
    initFullscreen();
    els.clearFocus.addEventListener('click', () => store.dispatch({ op: 'clear_focus' }));
    els.measure.addEventListener('change', () => store.dispatch({ op: 'set_measure', measure: els.measure.value }));
    els.size.addEventListener('change', () => store.dispatch({ op: 'set_view', height_mode: els.size.value }));
    els.hideContext.addEventListener('change', () => store.dispatch({ op: 'set_view', hide_context: els.hideContext.checked }));
    els.topNApply.addEventListener('click', applyTopN);
    AXES.forEach(a => els.topN[a].addEventListener('keydown', e => { if (e.key === 'Enter') applyTopN(); }));
    els.customerSearch.addEventListener('input', () => {
      clearTimeout(ui.searchTimer);
      ui.searchTimer = setTimeout(searchCustomers, 250);
    });
    els.customerApply.addEventListener('click', () => store.dispatch({ op: 'filter_customers', customers: [...ui.customerPick] }));
    $('#pane-olap').addEventListener('keydown', e => {
      const modal = document.getElementById('ingest-modal');
      if (e.key !== 'Escape' || (modal && !modal.hidden)) return;
      const s = store.getState();
      if (s.state && s.state.focus) { e.preventDefault(); store.dispatch({ op: 'clear_focus' }); }
    });
    renderEmpty();
  }

  // Full screen for the cube card. Uses the Fullscreen API; where that is missing or refused
  // (no user activation, iOS Safari), the card becomes a fixed overlay instead.
  function initFullscreen() {
    const btn = $('#olap-fullscreen');
    const card = els.viewport.closest('.olap-viewport-card');
    if (!btn || !card) return;
    const isOn = () => document.fullscreenElement === card || card.classList.contains('is-fullscreen');
    const sync = () => {
      const on = isOn();
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      btn.textContent = on ? '✕ Exit full screen' : '⛶ Full screen';
      document.body.classList.toggle('olap-fs-lock', card.classList.contains('is-fullscreen'));
      renderer.resize();
    };
    const overlay = (on) => { card.classList.toggle('is-fullscreen', on); sync(); };
    btn.addEventListener('click', () => {
      if (isOn()) {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else overlay(false);
      } else if (card.requestFullscreen) {
        card.requestFullscreen().catch(() => overlay(true));
      } else {
        overlay(true);
      }
      els.viewport.focus();
    });
    document.addEventListener('fullscreenchange', sync);
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && card.classList.contains('is-fullscreen')) overlay(false); });
  }

  function applyTopN() {
    const s = store.getState();
    if (!s.state) return;
    const max = s.meta ? s.meta.limits.max_top_n : 25;
    const op = { op: 'set_top_n' };
    for (const a of AXES) {
      const n = parseInt(els.topN[a].value, 10);
      if (!Number.isFinite(n) || n < 1 || n > max) { showAlert(`Top-N for ${TITLES[a]} must be between 1 and ${max}.`); return; }
      op[a] = n;
    }
    store.dispatch(op);
  }

  async function searchCustomers() {
    const s = store.getState();
    if (!s.datasetId) return;
    const seq = ++ui.searchSeq;
    const q = els.customerSearch.value.trim();
    try {
      const res = await deps.api(`${deps.apiBase}/olap/customers?dataset_id=${encodeURIComponent(s.datasetId)}&q=${encodeURIComponent(q)}&limit=20`);
      if (seq !== ui.searchSeq || store.getState().datasetId !== s.datasetId) return;
      ui.customerResults = res.customers || [];
      renderCustomerResults();
    } catch (err) {
      if (seq === ui.searchSeq) showAlert(err.message);
    }
  }

  // ── public API ─────────────────────────────────────────────────────────────

  function setDataset(id) {
    if (!store) return;
    ui.customerPick = new Set();
    ui.customerResults = [];
    if (els.customerSearch) els.customerSearch.value = '';
    renderer && renderer.clear();
    lastRendered = { state: null, result: null };
    clearTimeout(ui.searchTimer);
    ui.searchSeq += 1;  // drop any in-flight search (and its error) from the previous dataset
    store.setDataset(id);
  }

  function setVisible(v) {
    visible = Boolean(v);
    if (renderer) renderer.setVisible(visible);
  }

  // ── store -> view ──────────────────────────────────────────────────────────

  function onStoreChange(snap, change) {
    els.loading.hidden = !snap.pending;
    if (snap.pending) els.loading.querySelector('span').textContent = snap.pending === 'Loading the cube' ? 'Loading the cube…' : 'Running SQL…';
    if (change.type === 'error') {
      showAlert(snap.error.message);
      if (!snap.result) renderEmpty(snap);
      return;
    }
    if (change.type === 'pending') return;
    if (change.type === 'dataset' || !snap.result) { hideAlert(); renderEmpty(snap); return; }
    hideAlert();
    if (!lastRendered.state || JSON.stringify(lastRendered.state.customers) !== JSON.stringify(snap.state.customers)) {
      ui.customerPick = new Set(snap.state.customers);
    }
    if (change.reason !== 'operation' || (change.operation && change.operation.op !== 'dice')) {
      if (!lastRendered.result || lastRendered.result.query_key !== snap.result.query_key) ui.diceDraft = null;
    }
    const t0 = performance.now();
    els.empty.hidden = true;
    els.workspace.hidden = false;
    // Each panel renders independently: a failure in one is reported and never blocks the others or the cube.
    const safe = (name, fn) => {
      try { return fn(); } catch (err) { console.error(`OLAP ${name} panel failed:`, err); showAlert(`The ${name} panel could not be shown: ${err.message}`); return null; }
    };
    safe('controls', () => renderControls(snap));
    safe('breadcrumb', () => renderBreadcrumb(snap));
    safe('KPI', () => renderKpis(snap));
    safe('table', () => renderTable(snap));
    safe('integrity', () => renderIntegrity(snap));
    safe('operation', () => renderOperation(snap));
    safe('SQL', () => renderSql(snap));
    safe('notes', () => renderNotes(snap));
    const t1 = performance.now();
    const scene = safe('3D', () => updateScene(snap, change));
    safe('legend', () => renderLegend(snap, scene));
    ui.timings = { panelsMs: Math.round((t1 - t0) * 10) / 10, sceneMs: Math.round((performance.now() - t1) * 10) / 10 };
    if (snap.lastOperation && change.reason === 'operation') announce(snap.lastOperation.summary);
    lastRendered = { state: snap.state, result: snap.result };
  }

  function renderEmpty(snap) {
    const loading = snap && snap.status === 'loading';
    els.workspace.hidden = !loading && !(snap && snap.result);
    els.empty.hidden = Boolean(snap && (snap.datasetId || snap.result));
    if (loading) {
      els.workspace.hidden = false;
      clear(els.kpis);
      clear(els.table);
      els.tableCaption.textContent = 'Loading the cube…';
    }
    if (snap && snap.status === 'error' && !snap.result) {
      els.workspace.hidden = true;
      els.empty.hidden = false;
      els.empty.querySelector('[data-role="title"]').textContent = 'The cube could not be built for this dataset';
      els.empty.querySelector('[data-role="text"]').textContent = snap.error ? snap.error.message : '';
    } else if (els.empty) {
      els.empty.querySelector('[data-role="title"]').textContent = 'Upload a CSV to build the cube.';
      els.empty.querySelector('[data-role="text"]').textContent =
        'The cube reads only the dataset chosen in the dataset menu. No cells, members or totals are shown until a loaded dataset is selected.';
    }
  }

  function showAlert(text) { els.alert.hidden = false; els.alert.textContent = text; }
  function hideAlert() { els.alert.hidden = true; els.alert.textContent = ''; }
  function announce(text) { els.live.textContent = text || ''; }

  function hintFor(change, snap) {
    const op = change.operation ? change.operation.op : change.reason;
    const prev = change.prevState;
    if (!prev || !change.prevResult) return {};
    if (prev.axis_order.join() !== snap.state.axis_order.join()) return { kind: 'pivot', from: prev.axis_order, to: snap.state.axis_order };
    const hierarchyChanged = JSON.stringify([prev.levels, prev.expanded]) !== JSON.stringify([snap.state.levels, snap.state.expanded]);
    if (op === 'rollup' || op === 'drilldown' || hierarchyChanged) return { kind: 'hierarchy', prevResult: change.prevResult, nextResult: snap.result };
    return {};
  }

  function updateScene(snap, change) {
    const scene = Core.layoutScene(snap.result, snap.state);
    root.__olapScene = scene;
    if (renderer && renderer.ok) renderer.setScene(scene, change.reason === 'load' ? { instant: true } : hintFor(change, snap));
    const r = snap.result;
    const ax = AXES.map(a => `${TITLES[a]} (${levelText(r.axes[a])})`).join(' by ');
    els.viewport.setAttribute('aria-label',
      `3D OLAP cube: ${ax}. ${r.grid.observed} cells with sales and ${r.grid.missing} empty combinations. ` +
      `Grand total ${Core.MEASURE_LABELS[snap.state.measure].toLowerCase()} ${measureText(snap.state.measure, r.totals)}. ` +
      'The table next to the cube lists the same values.');
    return scene;
  }

  // ── controls ───────────────────────────────────────────────────────────────

  function renderControls(snap) {
    const { state, result, meta } = snap;
    if (!state || !result) return;
    els.opButtons.querySelectorAll('[data-op]').forEach(b => {
      const on = b.dataset.op === ui.op;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    els.undo.disabled = !snap.canUndo;
    els.redo.disabled = !snap.canRedo;
    els.clearFocus.disabled = !state.focus;
    els.measure.value = state.measure;
    els.size.value = state.height_mode;
    els.hideContext.checked = state.hide_context;
    for (const a of AXES) {
      els.topN[a].value = String(state.top_n[a]);
      els.topN[a].max = String(meta ? meta.limits.max_top_n : 25);
    }
    const caps = meta && meta.capabilities;
    const custOk = caps ? caps.customer.available : true;
    els.customerSearch.disabled = !custOk;
    els.customerNote.textContent = custOk ? 'Customer is a filter dimension, not a cube axis.' : (caps.customer.reason || '');
    renderCustomerChips(state);
    renderCustomerResults();
    renderAxisSummary(result);
    renderOpPanel(snap);
  }

  function renderAxisSummary(result) {
    clear(els.axisSummary);
    for (const a of AXES) {
      const ax = result.axes[a];
      const text = ax.collapsed ? `${TITLES[a]}: rolled up to All`
        : `${TITLES[a]}: ${ax.visible_count} of ${ax.member_count.toLocaleString()} shown` +
          (ax.other_count ? ` (+ Other: ${ax.other_count.toLocaleString()})` : '') + (ax.pinned_count ? `, ${ax.pinned_count} pinned` : '');
      els.axisSummary.append(h('li', {}, text));
    }
  }

  function renderCustomerChips(state) {
    clear(els.customerChips);
    if (!state.customers.length) {
      els.customerChips.append(h('span', { class: 'olap-muted' }, 'No customer filter (all customers).'));
      return;
    }
    for (const c of state.customers) {
      const label = c === null ? 'Unknown customer' : c;
      els.customerChips.append(h('span', { class: 'olap-chip' }, label,
        h('button', { type: 'button', class: 'olap-chip-x', 'aria-label': `Remove customer ${label} from the filter`,
          onclick: () => store.dispatch({ op: 'filter_customers', customers: state.customers.filter(x => x !== c) }) }, '×')));
    }
  }

  function renderCustomerResults() {
    clear(els.customerResults);
    const state = store.getState().state;
    for (const c of ui.customerResults) {
      const id = `olap-cust-${Math.random().toString(36).slice(2)}`;
      const box = h('input', { type: 'checkbox', id });
      box.checked = ui.customerPick.has(c.key);
      box.addEventListener('change', () => { if (box.checked) ui.customerPick.add(c.key); else ui.customerPick.delete(c.key); });
      els.customerResults.append(h('li', {}, box, h('label', { for: id }, `${c.label} · ${money(c.revenue)} · ${Core.formatCount(c.invoices)} invoices`)));
    }
    els.customerApply.disabled = !state;
  }

  function axisSelect(id, value, axes, labelText) {
    const sel = h('select', { id, class: 'form-input' });
    axes.forEach(a => sel.append(option(a, TITLES[a], a === value)));
    return [h('label', { for: id, class: 'olap-field-label' }, labelText), sel];
  }

  function button(text, onclick, opts) {
    return h('button', { type: 'button', class: `btn btn-sm ${(opts && opts.secondary) ? 'btn-secondary' : 'btn-primary'}`,
      disabled: opts && opts.disabled, title: opts && opts.title, onclick }, text);
  }

  function field(...children) { return h('div', { class: 'olap-field' }, ...children); }

  function renderOpPanel(snap) {
    const { state, result, meta } = snap;
    const caps = meta ? meta.capabilities : null;
    const panel = clear(els.opPanel);
    const selAxes = new Set(state.selection ? AXES.filter(a => state.selection.kind === 'slice' ? state.selection.axis === a : (state.selection[a] || []).length) : []);
    const conflictNote = (a) => selAxes.has(a) ? `Clear the ${state.selection.kind} first: it uses the ${TITLES[a]} members.` : null;

    if (ui.op === 'rollup') {
      const axis = ui.rollupAxis || 'time';
      const [lab, sel] = axisSelect('olap-rollup-axis', axis, AXES, 'Axis');
      const ax = result.axes[axis];
      const note = ax.collapsed ? `${TITLES[axis]} is already at All.`
        : (axis === 'time' && state.expanded.time.length ? 'Collapses the deepest drill-down first.' : `${LEVEL_TITLES[ax.base_level]} → ${LEVEL_TITLES[parentLevel(axis, ax.base_level)]}`);
      sel.addEventListener('change', () => { ui.rollupAxis = sel.value; renderOpPanel(store.getState()); });
      panel.append(
        h('p', { class: 'olap-op-help' }, 'Roll-up moves one axis up its hierarchy; the parents are re-aggregated in SQL, not added up in the browser.'),
        h('div', { class: 'olap-field-row' }, field(lab, sel),
          button('Roll up', () => store.dispatch({ op: 'rollup', axis: sel.value }), { disabled: ax.collapsed || Boolean(conflictNote(axis)), title: conflictNote(axis) }),
          h('span', { class: 'olap-muted' }, conflictNote(axis) || note)));
    } else if (ui.op === 'drilldown') {
      const axis = ui.drillAxis || 'time';
      const [lab, sel] = axisSelect('olap-drill-axis', axis, AXES, 'Axis');
      sel.addEventListener('change', () => { ui.drillAxis = sel.value; renderOpPanel(store.getState()); });
      const ax = result.axes[axis];
      const memSel = h('select', { id: 'olap-drill-member', class: 'form-input' });
      const finest = !ax.collapsed && childLevel(axis, ax.base_level) === null;
      memSel.append(option('', ax.collapsed ? `All → ${LEVEL_TITLES[childLevel(axis, 'all')]}` :
        (finest ? 'Whole axis (finest level reached)' : `Whole axis: ${LEVEL_TITLES[ax.base_level]} → ${LEVEL_TITLES[childLevel(axis, ax.base_level)]}`), true, finest));
      members(result, axis).filter(m => m.can_drill).forEach(m => memSel.append(option(m.id, `${m.label} → ${LEVEL_TITLES[childLevel(axis, m.level)]}s`)));
      const geoBlocked = axis === 'geo' && caps && !caps.geo.available;
      const go = () => {
        const id = memSel.value;
        const m = id ? members(result, axis).find(x => x.id === id) : null;
        store.dispatch(m ? { op: 'drilldown', axis, member: memberRef(m) } : { op: 'drilldown', axis });
      };
      const blocked = conflictNote(axis) || (geoBlocked ? caps.geo.reason : null);
      panel.append(
        h('p', { class: 'olap-op-help' }, 'Drill-down replaces a member by its real children (other members keep their level), or lowers the whole axis one level. You can also click a cell and use the shortcuts next to “Focus”.'),
        h('div', { class: 'olap-field-row' }, field(lab, sel), field(h('label', { for: 'olap-drill-member', class: 'olap-field-label' }, 'Member'), memSel),
          button('Drill down', go, { disabled: Boolean(blocked) || (finest && !members(result, axis).some(m => m.can_drill)), title: blocked }),
          h('span', { class: 'olap-muted' }, blocked || '')));
    } else if (ui.op === 'slice') {
      const usable = AXES.filter(a => !result.axes[a].collapsed);
      const axis = usable.includes(ui.sliceAxis) ? ui.sliceAxis : (usable[0] || 'time');
      const [lab, sel] = axisSelect('olap-slice-axis', axis, usable, 'Axis');
      sel.addEventListener('change', () => { ui.sliceAxis = sel.value; renderOpPanel(store.getState()); });
      const memSel = h('select', { id: 'olap-slice-member', class: 'form-input' });
      members(result, axis).forEach(m => memSel.append(option(m.id, m.description ? `${m.label} · ${m.description.slice(0, 32)}` : m.label,
        state.selection && state.selection.kind === 'slice' && Core.memberRefId(state.selection.member) === m.id)));
      const go = () => {
        const m = members(result, axis).find(x => x.id === memSel.value);
        if (m) store.dispatch({ op: 'slice', axis, member: memberRef(m) });
      };
      panel.append(
        h('p', { class: 'olap-op-help' }, 'Slice fixes one axis to one member. The selected layer is pulled out of the cube; the rest stays as dimmed context (or hidden).'),
        h('div', { class: 'olap-field-row' }, field(lab, sel), field(h('label', { for: 'olap-slice-member', class: 'olap-field-label' }, 'Member'), memSel),
          button('Slice', go, { disabled: !usable.length }),
          state.selection && state.selection.kind === 'slice' ? button('Clear slice', () => store.dispatch({ op: 'clear_selection' }), { secondary: true }) : null));
    } else if (ui.op === 'dice') {
      if (!ui.diceDraft) {
        ui.diceDraft = {};
        for (const a of AXES) {
          ui.diceDraft[a] = state.selection && state.selection.kind === 'dice' ? (state.selection[a] || []).map(Core.memberRefId) : [];
        }
      }
      const picked = (a) => members(result, a).filter(m => ui.diceDraft[a].includes(m.id));
      const diceAxes = () => AXES.filter(a => !result.axes[a].collapsed && picked(a).length).length;
      const applyBtn = button('Apply dice', () => {
        const op = { op: 'dice' };
        for (const a of AXES) op[a] = picked(a).map(memberRef);
        ui.diceDraft = null;
        store.dispatch(op);
      }, { disabled: diceAxes() < 2 });
      const groups = [];
      for (const a of AXES) {
        if (result.axes[a].collapsed) continue;
        const list = h('div', { class: 'olap-dice-list', role: 'group', 'aria-label': `${TITLES[a]} members` });
        members(result, a).forEach((m, i) => {
          const id = `olap-dice-${a}-${i}`;
          const box = h('input', { type: 'checkbox', id, value: m.id });
          box.checked = ui.diceDraft[a].includes(m.id);
          box.addEventListener('change', () => {
            const cur = new Set(ui.diceDraft[a]);
            if (box.checked) cur.add(m.id); else cur.delete(m.id);
            ui.diceDraft[a] = [...cur];
            applyBtn.disabled = diceAxes() < 2;
          });
          list.append(h('div', { class: 'olap-check' }, box, h('label', { for: id }, m.description ? `${m.label} · ${m.description.slice(0, 22)}` : m.label)));
        });
        groups.push(h('fieldset', { class: 'olap-dice-group' }, h('legend', {}, TITLES[a]), list));
      }
      panel.append(
        h('p', { class: 'olap-op-help' }, 'Dice keeps member sets on two or more axes. Selected members keep their positions; each contiguous block gets its own boundary.'),
        h('div', { class: 'olap-dice' }, ...groups),
        h('div', { class: 'olap-field-row' }, applyBtn,
          state.selection && state.selection.kind === 'dice' ? button('Clear dice', () => { ui.diceDraft = null; store.dispatch({ op: 'clear_selection' }); }, { secondary: true }) : null,
          h('span', { class: 'olap-muted' }, 'Choose members on at least two axes.')));
    } else if (ui.op === 'pivot') {
      const order = state.axis_order;
      const swap = (i, j) => button(`Swap ${'XYZ'[i]} ⇄ ${'XYZ'[j]} (${TITLES[order[i]]} ⇄ ${TITLES[order[j]]})`,
        () => store.dispatch({ op: 'pivot', swap: [order[i], order[j]] }), { secondary: true });
      panel.append(
        h('p', { class: 'olap-op-help' }, `Pivot changes which axis is drawn where; cells and totals are unchanged. Now X = ${TITLES[order[0]]}, Y = ${TITLES[order[1]]}, Z = ${TITLES[order[2]]}. The table rows/columns follow X and Y.`),
        h('div', { class: 'olap-field-row' }, swap(0, 1), swap(1, 2), swap(0, 2),
          button('Rotate axes', () => store.dispatch({ op: 'pivot', rotate: 'forward' }))));
    } else if (ui.op === 'cube') {
      const on = state.show_totals;
      const b = button(on ? 'Hide CUBE totals' : 'Show CUBE totals', () => store.dispatch({ op: 'cube', show_totals: !on }));
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      panel.append(
        h('p', { class: 'olap-op-help' }, 'GROUP BY CUBE computes every grouping set. Subtotal slabs sit after each axis\' last member and the grand total in the far corner; click a total to focus the cells it adds up.'),
        h('div', { class: 'olap-field-row' }, b, h('span', { class: 'olap-muted' }, `${snap.result.grid.total_cells} total cells computed; integrity checks below.`)));
    }
  }

  function childLevel(axis, level) {
    const lv = { time: ['all', 'year', 'quarter', 'month', 'day'], geo: ['all', 'country'], product: ['all', 'product'] }[axis];
    const i = lv.indexOf(level);
    return i >= 0 && i + 1 < lv.length ? lv[i + 1] : null;
  }
  function parentLevel(axis, level) {
    const lv = { time: ['all', 'year', 'quarter', 'month', 'day'], geo: ['all', 'country'], product: ['all', 'product'] }[axis];
    const i = lv.indexOf(level);
    return i > 0 ? lv[i - 1] : 'all';
  }

  // ── breadcrumb, KPIs ───────────────────────────────────────────────────────

  function renderBreadcrumb(snap) {
    const { state, result } = snap;
    const bc = clear(els.breadcrumb);
    for (const a of AXES) {
      const ax = result.axes[a];
      const item = h('li', {}, h('strong', {}, `${TITLES[a]}: `), levelText(ax));
      if (a === 'time' && state.expanded.time.length) {
        item.append(h('span', { class: 'olap-muted' }, ` · drilled: ${state.expanded.time.map(k => timeLabel(k)).join(', ')}`));
      }
      bc.append(item);
    }
    if (state.focus && state.focus.kind === 'drill') {
      const m = state.focus.member;
      const path = [];
      let k = m.key;
      while (k) { path.unshift(timeLabel(k)); k = timeParent(k); }
      bc.append(h('li', { class: 'olap-crumb-focus' }, h('strong', {}, 'Drill: '), ['All'].concat(path).join(' › '),
        button('Up', () => store.dispatch({ op: 'rollup', axis: state.focus.axis, member: m }), { secondary: true, title: `Collapse ${timeLabel(m.key)}` })));
    }
    if (state.focus && state.focus.kind === 'cell') {
      const index = Core.indexView(result);
      const parts = AXES.map(a => Core.memberLabel(index, a, state.focus.cell[a]));
      const crumb = h('li', { class: 'olap-crumb-focus' }, h('strong', {}, 'Focus: '), parts.join(' × '));
      // Shortcuts from the focused cell: drill its time member, slice by one of its members.
      const tm = Core.memberOf(index, 'time', state.focus.cell.time);
      if (tm && tm.kind === 'member' && tm.can_drill && !(state.selection && state.selection.kind === 'slice' && state.selection.axis === 'time')) {
        crumb.append(button(`Drill ${tm.label}`, () => store.dispatch({ op: 'drilldown', axis: 'time', member: memberRef(tm) }), { secondary: true }));
      }
      for (const a of AXES) {
        const m = Core.memberOf(index, a, state.focus.cell[a]);
        if (m && m.kind === 'member') crumb.append(button(`Slice ${TITLES[a]} = ${m.label}`, () => store.dispatch({ op: 'slice', axis: a, member: memberRef(m) }), { secondary: true }));
      }
      bc.append(crumb);
    }
    if (state.selection) {
      let label = result.selection ? result.selection.label : state.selection.kind;
      if (state.selection.kind === 'dice') {
        const index = Core.indexView(result);
        label = AXES.filter(a => (state.selection[a] || []).length).map(a => {
          const names = state.selection[a].map(m => Core.memberLabel(index, a, Core.memberRefId(m)).split(' · ')[0]);
          return `${TITLES[a]}: ${names.slice(0, 5).join(', ')}${names.length > 5 ? ` +${names.length - 5} more` : ''}`;
        }).join(' × ');
      }
      bc.append(h('li', { class: 'olap-crumb-selection' }, h('strong', {}, state.selection.kind === 'slice' ? 'Slice: ' : 'Dice: '), label,
        h('button', { type: 'button', class: 'olap-chip-x', 'aria-label': `Clear the ${state.selection.kind}`, onclick: () => store.dispatch({ op: 'clear_selection' }) }, '×')));
    }
    if (state.customers.length) bc.append(h('li', {}, h('strong', {}, 'Customers: '), `${state.customers.length} selected`));
  }

  function timeParent(key) {
    if (/^\d{4}-\d{2}-\d{2}$/.test(key)) return key.slice(0, 7);
    if (/^\d{4}-\d{2}$/.test(key)) return `${key.slice(0, 4)}-Q${Math.floor((Number(key.slice(5, 7)) - 1) / 3) + 1}`;
    if (/^\d{4}-Q\d$/.test(key)) return key.slice(0, 4);
    return null;
  }
  function timeLabel(key) {
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    if (/^\d{4}-Q\d$/.test(key)) return `Q${key[6]} ${key.slice(0, 4)}`;
    if (/^\d{4}-\d{2}$/.test(key)) return `${months[Number(key.slice(5, 7)) - 1]} ${key.slice(0, 4)}`;
    return key;
  }

  function kpi(label, value, sub) {
    return h('div', { class: 'kpi olap-kpi' }, h('span', { class: 'kpi-label' }, label), h('span', { class: 'kpi-value' }, value), sub ? h('span', { class: 'kpi-sub' }, sub) : null);
  }

  function renderKpis(snap) {
    const { state, result } = snap;
    const sel = result.selection;
    const t = sel ? sel.totals : result.totals;
    const scope = sel ? `${sel.kind === 'slice' ? 'Slice' : 'Dice'}: ${sel.label}` : (state.customers.length ? 'Customer filter applied' : 'All loaded lines');
    clear(els.kpis).append(
      kpi(`${Core.MEASURE_LABELS[state.measure]} (${sel ? 'selection' : 'grand total'})`, measureText(state.measure, t), scope),
      kpi('Revenue', money(t.revenue), 'SUM(total_revenue)'),
      kpi('Quantity', Core.formatQuantity(t.quantity), 'SUM(quantity)'),
      kpi('Invoices', Core.formatCount(t.invoices), 'COUNT(DISTINCT invoice_no)'),
      kpi('Cells', `${result.grid.observed.toLocaleString()} / ${result.grid.base_cells.toLocaleString()}`, `with sales / in view · ${result.grid.missing.toLocaleString()} empty`),
    );
  }

  // ── table ──────────────────────────────────────────────────────────────────

  function renderTable(snap) {
    const { state, result } = snap;
    const t = result.table;
    const m = state.measure;
    const caption = { pivot: 'Pivot table', slice: 'Slice plane', dice: 'Dice result' }[t.kind];
    const axesText = t.col_axis ? `${TITLES[t.row_axis]} (rows) × ${TITLES[t.col_axis]} (columns)` : (t.row_axis ? `${TITLES[t.row_axis]}` : 'Grand total');
    els.tableCaption.textContent = `${caption}: ${axesText}${t.description ? ' — ' + t.description : ''} · ${Core.MEASURE_LABELS[m]}`;
    const v = t.verification;
    els.tableNote.textContent = `Computed in SQL by ${t.source}; ${v.values_compared} values checked against ${v.against}: ` +
      `${v.mismatches === 0 ? 'all equal' : v.mismatches + ' mismatch(es)'}. Margins are SQL totals, not sums of the visible cells.`;
    const table = clear(els.table);
    const cap = h('caption', { class: 'sr-only' }, els.tableCaption.textContent);
    table.append(cap);
    const thead = h('thead');
    const hr = h('tr', {}, h('th', { scope: 'col' }, t.row_axis ? TITLES[t.row_axis] : ''));
    if (t.col_axis) t.cols.forEach(c => hr.append(h('th', { scope: 'col', class: c.kind !== 'member' ? 'olap-th-other' : null, title: c.label }, c.label)));
    hr.append(h('th', { scope: 'col', class: 'olap-th-total' }, t.col_axis ? `All ${TITLES[t.col_axis].toLowerCase()}` : 'Total'));
    thead.append(hr);
    const tbody = h('tbody');
    t.rows.forEach((r, i) => {
      const tr = h('tr', {}, h('th', { scope: 'row', class: r.kind !== 'member' ? 'olap-th-other' : null, title: r.label }, r.label));
      if (t.col_axis) t.values[i].forEach(v => tr.append(cellTd(m, v)));
      tr.append(cellTd(m, t.row_totals[i], 'olap-td-total'));
      tbody.append(tr);
    });
    const tf = h('tr', { class: 'olap-tr-total' }, h('th', { scope: 'row' }, t.row_axis ? `All ${TITLES[t.row_axis].toLowerCase()}` : 'Total'));
    if (t.col_axis) t.col_totals.forEach(v => tf.append(cellTd(m, v, 'olap-td-total')));
    tf.append(cellTd(m, t.grand_total, 'olap-td-grand'));
    tbody.append(tf);
    table.append(thead, tbody);
  }

  function cellTd(measure, v, cls) {
    if (!v) return h('td', { class: `num olap-td-empty ${cls || ''}`, title: 'No transactions' }, '·');
    return h('td', { class: `num ${cls || ''}`, title: `Revenue ${money(v.revenue)} · Quantity ${Core.formatQuantity(v.quantity)} · Invoices ${Core.formatCount(v.invoices)} · Lines ${Core.formatCount(v.lines)}` },
      measureText(measure, v));
  }

  // ── integrity, operation, SQL, notes, legend ──────────────────────────────

  function renderIntegrity(snap) {
    const integ = snap.result.integrity;
    els.integrityBadge.textContent = integ.passed ? `All ${integ.checks.length} checks passed` : `${integ.checks.filter(c => !c.passed).length} check(s) failed`;
    els.integrityBadge.className = `badge ${integ.passed ? 'badge-green' : 'badge-red'}`;
    const list = clear(els.integrity);
    for (const c of integ.checks) {
      const vals = Object.entries(c.values).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${formatCheckValue(c.measure, k, v)}`).join(' · ');
      list.append(h('li', { class: c.passed ? 'olap-ok' : 'olap-fail' },
        h('span', { class: 'olap-check-mark', 'aria-hidden': 'true' }, c.passed ? '✓' : '✗'),
        h('span', { class: 'sr-only' }, c.passed ? 'Passed: ' : 'Failed: '),
        h('span', { class: 'olap-check-label' }, c.label), h('span', { class: 'olap-check-values' }, vals),
        c.detail ? h('span', { class: 'olap-muted olap-check-detail' }, c.detail) : null));
    }
    list.append(h('li', { class: 'olap-muted olap-integrity-scope' }, `Scope: ${integ.scope}.`));
  }

  function formatCheckValue(measure, key, v) {
    if (v === null || v === undefined) return '—';
    if (typeof v === 'string' && (measure === 'revenue' || /revenue/.test(key))) return `${money(v)} (exact ${v})`;
    if (typeof v === 'string' && (measure === 'quantity' || /quantity/.test(key))) return Core.formatQuantity(v);
    return typeof v === 'number' ? Core.formatCount(v) : String(v);
  }

  function renderOperation(snap) {
    const box = clear(els.operation);
    const op = snap.lastOperation;
    if (!op) { box.append(h('p', { class: 'olap-muted' }, 'No operation yet. Choose one above.')); return; }
    const m = snap.state.measure;
    box.append(h('p', {}, h('strong', {}, `${op.op.replace(/_/g, ' ')}: `), op.summary));
    if (op.before && op.after) {
      box.append(h('p', { class: 'olap-muted' }, `Grand total before: ${measureText(m, op.before)} · after: ${measureText(m, op.after)}` +
        (op.before.revenue === op.after.revenue ? ' (unchanged)' : '')));
    }
    const rec = op.reconciliation;
    if (rec) {
      box.append(h('p', {}, h('span', { class: `badge ${rec.passed ? 'badge-green' : 'badge-red'}` }, rec.passed ? 'Parents = sum of children' : 'Mismatch'),
        ` ${rec.parents_checked} parent(s) at ${LEVEL_TITLES[rec.parent_level]} level vs. their ${LEVEL_TITLES[rec.child_level].toLowerCase()} children, computed in SQL.`));
      const table = h('table', { class: 'tbl olap-rec-table' },
        h('caption', { class: 'sr-only' }, 'Parent and children reconciliation'),
        h('thead', {}, h('tr', {}, ['Parent', 'Children', 'Revenue (parent)', 'Revenue (Σ children)', 'Quantity (parent / Σ)', 'Invoices (parent / Σ children)', ''].map(x => h('th', { scope: 'col' }, x)))));
      const tb = h('tbody');
      rec.rows.slice(0, 12).forEach(r => tb.append(h('tr', {}, h('th', { scope: 'row' }, r.parent_label), h('td', { class: 'num' }, String(r.children)),
        h('td', { class: 'num' }, money(r.revenue.parent)), h('td', { class: 'num' }, money(r.revenue.children_sum)),
        h('td', { class: 'num' }, `${Core.formatQuantity(r.quantity.parent)} / ${Core.formatQuantity(r.quantity.children_sum)}`),
        h('td', { class: 'num' }, `${Core.formatCount(r.invoices.parent)} / ${Core.formatCount(r.invoices.children_sum)}`),
        h('td', {}, r.passed ? '✓' : '✗'))));
      table.append(tb);
      box.append(table, h('p', { class: 'olap-muted' }, rec.invoice_note));
    }
  }

  function renderSql(snap) {
    const box = clear(els.sql);
    const entries = (snap.result.sql || []).map(s => ({ ...s, scope: 'view' }))
      .concat(((snap.lastOperation && snap.lastOperation.sql) || []).map(s => ({ ...s, scope: 'operation' })));
    const total = entries.filter(e => !e.cached).reduce((acc, e) => acc + e.elapsed_ms, 0);
    box.append(h('p', { class: 'olap-muted' }, `${entries.length} statement(s) for this view; ${entries.filter(e => !e.cached).length} executed now (${total.toFixed(1)} ms in DuckDB), ${entries.filter(e => e.cached).length} served from the result cache (original timing shown). Assembly took ${snap.result.elapsed_ms} ms${snap.result.served_from_cache ? ' (cached view)' : ''}.`));
    for (const e of entries) {
      const sum = h('summary', {}, h('code', {}, e.purpose), ` · ${e.elapsed_ms} ms · ${e.rows} row(s)`, e.cached ? h('span', { class: 'badge badge-slate' }, 'cached') : null);
      const det = h('details', { class: 'olap-sql-entry' }, sum);
      if (e.sql) det.append(h('pre', {}, e.sql));
      else det.append(h('p', { class: 'olap-muted' }, `SQL text hidden by configuration (fingerprint ${e.fingerprint}).`));
      if (e.params && Object.keys(e.params).length) det.append(h('pre', { class: 'olap-sql-params' }, 'Bound parameters: ' + JSON.stringify(e.params, null, 1)));
      box.append(det);
    }
  }

  function renderNotes(snap) {
    const box = clear(els.notes);
    const notes = snap.result.notes || [];
    if (!notes.length) { box.append(h('li', { class: 'olap-muted' }, 'No notes for this view.')); return; }
    notes.forEach(n => box.append(h('li', {}, n)));
  }

  function renderLegend(snap, scene) {
    const { state } = snap;
    const top = scene && scene.scale && scene.scale.base.text !== null ? scene.scale.base.text : null;
    const fmt = v => (v === null || v === undefined) ? '—' : measureText(state.measure, { [state.measure]: v });
    const stops = [0, 0.25, 0.5, 0.75, 1].map(t => { const c = Core.rampColor(t); return `rgb(${c.map(x => Math.round(x * 255)).join(',')}) ${t * 100}%`; });
    const swatch = (rgb, text, cls) => h('span', { class: `olap-swatch ${cls || ''}` }, h('i', { style: `background: rgb(${rgb.map(x => Math.round(x * 255)).join(',')})` }), text);
    clear(els.legend).append(
      h('div', { class: 'olap-legend-title' }, `${Core.MEASURE_LABELS[state.measure]} per cell · square-root colour scale over the active cells`),
      h('div', { class: 'olap-legend-ramp' }, h('span', {}, '0'), h('i', { class: 'olap-ramp', style: `background: linear-gradient(90deg, ${stops.join(', ')})` }), h('span', {}, fmt(top))),
      h('div', { class: 'olap-legend-keys' },
        swatch(Core.COLORS.other, 'Other'), swatch(Core.COLORS.negative, '< 0 (net returns)'),
        state.show_totals ? swatch(Core.COLORS.subtotal, 'Subtotal') : null, state.show_totals ? swatch(Core.COLORS.grand, 'Grand total') : null,
        h('span', { class: 'olap-swatch olap-swatch-ghost' }, h('i'),
          scene && scene.outlineMissing === false ? `No sales (${snap.result.grid.missing.toLocaleString()} empty combinations, not outlined: sparse view)` : 'No sales (outline)'),
        h('span', { class: 'olap-swatch olap-swatch-context' }, h('i'), 'Context')),
    );
  }

  // ── tooltip ────────────────────────────────────────────────────────────────

  function showTooltip(inst, at) {
    const tip = els.tooltip;
    const snap = store.getState();
    if (!inst || !at || !snap.result) { tip.hidden = true; return; }
    const index = Core.indexView(snap.result);
    const cell = inst.cell;
    clear(tip);
    const kind = cell.kind === 'base' ? (inst.other ? 'Other bucket' : 'Cell') : (cell.kind === 'grand_total' ? 'Grand total' : 'Subtotal');
    tip.append(h('div', { class: 'olap-tip-kind' }, kind));
    for (const a of AXES) tip.append(h('div', { class: 'olap-tip-row' }, h('span', {}, TITLES[a]), h('strong', {}, Core.memberLabel(index, a, cell.coords[a]))));
    if (!cell.observed) {
      tip.append(h('div', { class: 'olap-tip-empty' }, 'No transactions recorded for this combination.'));
    } else {
      tip.append(
        h('div', { class: 'olap-tip-row' }, h('span', {}, 'Revenue'), h('strong', {}, money(cell.revenue))),
        h('div', { class: 'olap-tip-row' }, h('span', {}, 'Quantity'), h('strong', {}, Core.formatQuantity(cell.quantity))),
        h('div', { class: 'olap-tip-row' }, h('span', {}, 'Invoices'), h('strong', {}, Core.formatCount(cell.invoices))),
        h('div', { class: 'olap-tip-row' }, h('span', {}, 'Lines'), h('strong', {}, Core.formatCount(cell.lines))));
      if (Number(cell[snap.state.measure]) === 0) tip.append(h('div', { class: 'olap-tip-empty' }, 'Observed lines net to zero.'));
      tip.append(h('div', { class: 'olap-tip-hint' }, cell.kind === 'base' ? 'Click to focus · then use Drill in the Focus bar' : 'Click to focus the cells it adds up'));
    }
    tip.hidden = false;
    const x = Math.min(at.x + 14, at.w - tip.offsetWidth - 8);
    const y = Math.min(at.y + 14, at.h - tip.offsetHeight - 8);
    tip.style.transform = `translate(${Math.max(4, x)}px, ${Math.max(4, y)}px)`;
  }

  function debugSnapshot() {
    const snap = store ? store.getState() : null;
    return {
      store: snap ? { status: snap.status, pending: snap.pending, datasetId: snap.datasetId, state: snap.state, resultKey: snap.resultKey,
        past: snap.past.length, future: snap.future.length, error: snap.error } : null,
      renderer: renderer ? renderer.stats() : null,
      timings: ui.timings || null,
    };
  }

  root.OlapApp = {
    init, setDataset, setVisible, debugSnapshot,
    dispatch: (op) => store && store.dispatch(op),
    undo: () => store && store.undo(),
    redo: () => store && store.redo(),
    getState: () => (store ? store.getState() : null),
    renderer: () => renderer,
  };
}(typeof self !== 'undefined' ? self : this));
