/**
 * OLAP cube core: pure functions shared by the renderer and the UI (no DOM, no WebGL).
 *
 *  - exact decimal formatting of the API's decimal strings (no float rounding)
 *  - ONE role function, cellRole(), deciding LIT / CONTEXT / HIDDEN / GHOST / TOTAL
 *  - layoutScene(): derives every instance (position, size, colour, opacity, outline)
 *    from the canonical state + the documented query result
 *  - planTransition() / sampleTransition(): deterministic animation between scenes that
 *    always lands exactly on the target layout (no accumulated drift)
 *
 * Loaded as a classic script in the browser (window.OlapCore) and with require() in
 * the Node test-suite (tests/js).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.OlapCore = factory();
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const AXES = ['time', 'geo', 'product'];
  const ALL_ID = '~all';
  const OTHER_ID = '~other';
  const ROLES = Object.freeze({ LIT: 'LIT', CONTEXT: 'CONTEXT', HIDDEN: 'HIDDEN', GHOST: 'GHOST', TOTAL: 'TOTAL' });
  const AXIS_TITLES = { time: 'Time', geo: 'Geography', product: 'Product' };
  const MEASURE_LABELS = { revenue: 'Revenue', quantity: 'Quantity', invoices: 'Invoices' };

  // ── exact decimal formatting ────────────────────────────────────────────────

  /** Round a decimal string to `dp` places as floor(x * 10^dp + 0.5) (exact halves go up, so
   *  -0.005 -> 0.00 and 0.005 -> 0.01), using string arithmetic only. */
  function roundDecimal(value, dp) {
    if (value === null || value === undefined || value === '') return null;
    let s = String(value).trim();
    const neg = s[0] === '-';
    if (neg || s[0] === '+') s = s.slice(1);
    if (!/^\d*(\.\d*)?$/.test(s)) return null;
    let [ip, fp = ''] = s.split('.');
    ip = ip.replace(/^0+(?=\d)/, '') || '0';
    if (fp.length <= dp) {
      fp = fp.padEnd(dp, '0');
    } else {
      const rest = fp.slice(dp);
      // Magnitude rounds up from .5 for positives; negatives need strictly more than a half.
      const roundUp = neg ? rest > '5' + '0'.repeat(rest.length - 1) : rest[0] >= '5';
      const digits = (ip + fp.slice(0, dp)).split('').map(Number);
      if (roundUp) {
        let i = digits.length - 1;
        while (i >= 0 && digits[i] === 9) { digits[i] = 0; i -= 1; }
        if (i < 0) digits.unshift(1); else digits[i] += 1;
      }
      const all = digits.join('');
      ip = all.slice(0, all.length - dp) || '0';
      fp = all.slice(all.length - dp);
    }
    const zero = /^0*$/.test(ip + fp);
    return (neg && !zero ? '-' : '') + ip + (dp > 0 ? '.' + fp : '');
  }

  function groupThousands(text) {
    const neg = text[0] === '-';
    const body = neg ? text.slice(1) : text;
    const [ip, fp] = body.split('.');
    const grouped = ip.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return (neg ? '-' : '') + grouped + (fp !== undefined ? '.' + fp : '');
  }

  /** No currency is stored per dataset, so the symbol is optional (neutral number by default). */
  function formatMoney(value, symbol) {
    const r = roundDecimal(value, 2);
    if (r === null) return '—';
    const sym = symbol || '';
    return r[0] === '-' ? '-' + sym + groupThousands(r.slice(1)) : sym + groupThousands(r);
  }

  function formatQuantity(value) {
    if (value === null || value === undefined) return '—';
    const s = String(value);
    if (!s.includes('.')) return groupThousands(s);
    return groupThousands(roundDecimal(s, 4).replace(/\.?0+$/, ''));
  }

  function formatCount(value) {
    if (value === null || value === undefined) return '—';
    return groupThousands(String(value));
  }

  function formatMeasure(measure, measures, symbol) {
    if (!measures) return '—';
    if (measure === 'revenue') return formatMoney(measures.revenue, symbol);
    if (measure === 'quantity') return formatQuantity(measures.quantity);
    return formatCount(measures.invoices);
  }

  /** Numeric value of a measure for colour/size only (never for totals). */
  function measureNumber(measure, measures) {
    if (!measures) return null;
    const v = measures[measure];
    return v === null || v === undefined ? null : Number(v);
  }

  // ── view index ──────────────────────────────────────────────────────────────

  const indexCache = typeof WeakMap !== 'undefined' ? new WeakMap() : null;

  /** Lookup tables for a result (cached per result object; results are never mutated). */
  function indexView(result) {
    const hit = indexCache && indexCache.get(result);
    if (hit) return hit;
    const built = buildIndex(result);
    if (indexCache) indexCache.set(result, built);
    return built;
  }

  function buildIndex(result) {
    const axes = {};
    for (const axis of AXES) {
      const ax = result.axes[axis];
      const byId = new Map();
      ax.members.forEach(m => byId.set(m.id, m));
      if (ax.total) byId.set(ax.total.id, ax.total);
      axes[axis] = { ...ax, byId };
    }
    const cells = new Map();
    result.cells.forEach(c => cells.set(c.id, c));
    return { axes, cells };
  }

  function memberOf(index, axis, id) {
    return index.axes[axis].byId.get(id) || null;
  }

  function memberLabel(index, axis, id) {
    if (id === ALL_ID) {
      const total = index.axes[axis].total;
      return total ? total.label : 'All ' + AXIS_TITLES[axis].toLowerCase();
    }
    const m = memberOf(index, axis, id);
    if (!m) return id;
    return m.description ? `${m.label} · ${m.description}` : m.label;
  }

  // ── focus semantics & the single role function ─────────────────────────────

  function memberRefId(ref) {
    if (!ref) return null;
    const esc = ref.key === null ? '~null'
      : String(ref.key).replace(/[%|=~]/g, ch => '%' + ch.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0'))
        .replace(/[\x00-\x1f\x7f]/g, ch => '%' + ch.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0'));
    return `${ref.level}=${esc}`;
  }

  /** Is the cell inside the active slice / dice? (Totals over a selected axis aggregate beyond it: outside.) */
  function inSelection(cell, selection) {
    if (!selection) return true;
    if (selection.kind === 'slice') return cell.coords[selection.axis] === memberRefId(selection.member);
    for (const axis of AXES) {
      const members = selection[axis] || [];
      if (members.length && !members.some(m => memberRefId(m) === cell.coords[axis])) return false;
    }
    return true;
  }

  /** Is the cell inside the visual focus? drill: descendants of the drilled member; cell: its contributors. */
  function inFocus(cell, focus, index) {
    if (!focus) return true;
    if (focus.kind === 'drill') {
      const parentId = memberRefId(focus.member);
      const m = memberOf(index, focus.axis, cell.coords[focus.axis]);
      return Boolean(m && m.ancestors && m.ancestors.includes(parentId));
    }
    if (focus.kind === 'cell') {
      const target = focus.cell;
      const targetId = AXES.map(a => `${a}:${target[a]}`).join('|');
      if (cell.id === targetId) return true;
      if (cell.kind !== 'base') return false;
      return AXES.every(a => target[a] === ALL_ID || target[a] === cell.coords[a]);
    }
    return true;
  }

  /**
   * The only place that decides how a cell is shown.
   *   in scope (selection AND focus):  observed base -> LIT, observed total -> TOTAL, no lines -> GHOST
   *   out of scope:                    observed -> CONTEXT (HIDDEN when context is hidden), no lines -> HIDDEN
   * A "missing" combination (no fact lines, measures null) is never drawn as a filled cube; an observed
   * combination whose measure is exactly zero is LIT with the lowest colour.
   */
  function cellRole(cell, ctx) {
    const scoped = inSelection(cell, ctx.selection) && inFocus(cell, ctx.focus, ctx.index);
    if (!scoped) return cell.observed && !ctx.hideContext ? ROLES.CONTEXT : ROLES.HIDDEN;
    if (!cell.observed) return ctx.outlineMissing === false ? ROLES.HIDDEN : ROLES.GHOST;
    return cell.kind === 'base' ? ROLES.LIT : ROLES.TOTAL;
  }

  /**
   * Sparse cubes: missing combinations are outlined (GHOST) while the active region holds at most
   * GHOST_LIMIT of them; beyond that they are not drawn, so a mostly empty cube stays legible. They are
   * still counted (grid.missing), listed as empty in the table and reported as "no transactions".
   */
  const GHOST_LIMIT = 2500;
  function outlineMissing(result, ctx) {
    let missing = 0;
    for (const cell of result.cells) {
      if (!cell.observed && inSelection(cell, ctx.selection) && inFocus(cell, ctx.focus, ctx.index)) missing += 1;
      if (missing > GHOST_LIMIT) return false;
    }
    return true;
  }

  function isInteractive(role) { return role === ROLES.LIT || role === ROLES.TOTAL; }
  function isHoverable(role) { return isInteractive(role) || role === ROLES.GHOST; }

  // ── colour ──────────────────────────────────────────────────────────────────

  const RAMP = [ // restrained sequential ramp, readable on the dark background
    [0.00, [0.215, 0.300, 0.460]],
    [0.35, [0.180, 0.440, 0.560]],
    [0.70, [0.231, 0.627, 0.580]],
    [1.00, [0.835, 0.902, 0.659]],
  ];
  const COLORS = {
    other: [0.47, 0.52, 0.58],
    negative: [0.70, 0.40, 0.44],
    subtotal: [0.62, 0.55, 0.40],
    grand: [0.93, 0.84, 0.60],
    context: [0.20, 0.25, 0.33],
    outlineLit: [0.55, 0.62, 0.71],
    outlineTotal: [0.95, 0.89, 0.71],
    outlineGhost: [0.42, 0.47, 0.55],
    outlineFocus: [0.98, 0.99, 1.00],
  };

  function lerp(a, b, t) { return a + (b - a) * t; }
  function mix(c1, c2, t) { return [lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t)]; }

  function rampColor(t) {
    const x = Math.max(0, Math.min(1, t));
    for (let i = 1; i < RAMP.length; i += 1) {
      if (x <= RAMP[i][0]) {
        const [p0, c0] = RAMP[i - 1];
        const [p1, c1] = RAMP[i];
        return mix(c0, c1, (x - p0) / (p1 - p0));
      }
    }
    return RAMP[RAMP.length - 1][1].slice();
  }

  /** Linear position of a value in [0, max] (used for cell sizes). */
  function normalized(value, scale) {
    if (value === null || !scale) return 0;
    const max = Number(scale.max);
    if (!(max > 0)) return 0;
    return Math.max(0, Math.min(1, value / max));
  }

  /** Colour position: square-root scale, so typical (right-skewed) sales values spread over the ramp. */
  function colorPosition(value, scale) {
    return Math.sqrt(normalized(value, scale));
  }

  // ── layout ──────────────────────────────────────────────────────────────────

  const SPACING = 1.0;
  const CELL = 0.8;
  const TOTAL_GAP = 0.7;
  const SLICE_GAP = 1.8;
  const SLAB = 0.3;        // thickness of total slabs, as a fraction of a cell, along their aggregated axes
  const LABEL_OFFSET = 0.8;

  function sizeFor(mode, t) {
    if (mode === 'uniform') return CELL;
    let f = t;
    if (mode === 'sqrt') f = Math.sqrt(t);
    else if (mode === 'log') f = Math.log1p(9 * t) / Math.log(10);
    return CELL * (0.3 + 0.7 * f);
  }

  /** Member coordinates along one axis, centred on 0. Totals sit beyond the first member (the far side). */
  function axisCoordinates(ax) {
    const map = new Map();
    const n = ax.members.length;
    ax.members.forEach((m, i) => map.set(m.id, (i - (n - 1) / 2) * SPACING));
    const max = ((n - 1) / 2) * SPACING;
    const min = -max;
    let totalAt = null;
    if (ax.total && !ax.collapsed) {
      totalAt = min - SPACING * (1 + TOTAL_GAP);
      map.set(ALL_ID, totalAt);
    }
    return { map, min, max, n, totalAt };
  }

  function runs(indices) {
    const sorted = [...indices].sort((a, b) => a - b);
    const out = [];
    for (const i of sorted) {
      const last = out[out.length - 1];
      if (last && i === last[1] + 1) last[1] = i; else out.push([i, i]);
    }
    return out;
  }

  /**
   * Where a label goes for the current camera: along its axis at `label.at`, on the cube edge that
   * is on the silhouette for this viewpoint, so labels never sit on top of the cells.
   */
  const LABEL_EDGES = [[1, 2], [0, 2], [1, 0]]; // dim -> [dim placed on the hidden side, dim placed on the visible side]
  function labelAnchor(label, bounds, camera) {
    const p = [0, 0, 0];
    p[label.dim] = label.at;
    const [hiddenDim, visibleDim] = LABEL_EDGES[label.dim];
    const towards = d => camera[d] > bounds.center[d];
    p[hiddenDim] = towards(hiddenDim) ? bounds.min[hiddenDim] - LABEL_OFFSET : bounds.max[hiddenDim] + LABEL_OFFSET;
    p[visibleDim] = towards(visibleDim) ? bounds.max[visibleDim] + LABEL_OFFSET * 0.6 : bounds.min[visibleDim] - LABEL_OFFSET * 0.6;
    return p;
  }

  /**
   * Derive the complete scene from (state, result). Deterministic: the same inputs always give
   * bit-identical positions, so returning to a state restores the exact layout.
   */
  function layoutScene(result, state) {
    const index = indexView(result);
    const order = state.axis_order;
    const coords = {};
    for (const axis of AXES) coords[axis] = axisCoordinates(result.axes[axis]);
    const dimOf = axis => order.indexOf(axis);
    const ctx = { selection: state.selection, focus: state.focus, hideContext: state.hide_context, index };
    ctx.outlineMissing = outlineMissing(result, ctx);
    const ranges = result.value_range || {};
    const measure = result.measure;

    // Slice: the selected layer is pulled out of the cube, towards the viewer, along the sliced axis.
    let slice = null;
    if (state.selection && state.selection.kind === 'slice') {
      const axis = state.selection.axis;
      const mid = memberRefId(state.selection.member);
      const at = coords[axis].map.get(mid);
      if (at !== undefined) slice = { axis, mid, at, to: coords[axis].max + SLICE_GAP * SPACING };
    }
    const along = (axis, id) => {
      if (slice && axis === slice.axis && id === slice.mid) return slice.to;
      const v = coords[axis].map.get(id);
      return v === undefined ? 0 : v;
    };
    const focusId = state.focus && state.focus.kind === 'cell'
      ? AXES.map(a => `${a}:${state.focus.cell[a]}`).join('|') : null;

    // Colour scale: normalised over the cells that are currently active (LIT / TOTAL), so a drilled
    // member's children use the whole ramp even when context members are much larger. Presentation only.
    const roles = result.cells.map(cell => cellRole(cell, ctx));
    const activeMax = (kind, fallback) => {
      let best = { max: 0, text: null };
      result.cells.forEach((cell, i) => {
        if (!cell.observed || (kind === 'base') !== (cell.kind === 'base') || cell.kind === 'grand_total') return;
        if (roles[i] !== ROLES.LIT && roles[i] !== ROLES.TOTAL) return;
        if (kind === 'base' && AXES.some(a => cell.coords[a] === OTHER_ID)) return;
        const v = measureNumber(measure, cell);
        if (v !== null && v > best.max) best = { max: v, text: cell[measure] };
      });
      if (!best.text && fallback) best = { max: Number(fallback.max), text: fallback.max };
      return best;
    };
    const scale = { measure, base: activeMax('base', ranges.base), subtotal: activeMax('subtotal', ranges.subtotal) };

    const instances = [];
    result.cells.forEach((cell, i) => {
      const role = roles[i];
      const p = [0, 0, 0];
      for (const axis of AXES) p[dimOf(axis)] = along(axis, cell.coords[axis]);
      const isOther = AXES.some(a => cell.coords[a] === OTHER_ID);
      const value = measureNumber(measure, cell);
      const sc = cell.kind === 'base' ? scale.base : scale.subtotal;
      const t = normalized(value, sc);
      const tc = colorPosition(value, sc);
      let color;
      if (cell.kind === 'grand_total') color = COLORS.grand.slice();
      else if (cell.kind === 'subtotal') color = mix(COLORS.subtotal, COLORS.grand, 0.6 * tc);
      else if (value !== null && value < 0) color = COLORS.negative.slice();
      else if (isOther) color = mix(COLORS.other, rampColor(tc), 0.25);
      else color = rampColor(tc);
      if (role === ROLES.CONTEXT) color = COLORS.context.slice();

      let edge = cell.observed && cell.kind === 'base' ? sizeFor(state.height_mode, t) : CELL;
      if (isOther && cell.kind === 'base') edge *= 0.72; // aggregate bucket: drawn smaller, neutral colour
      const size = [edge, edge, edge];
      if (cell.kind === 'subtotal') {
        for (const axis of AXES) if (cell.coords[axis] === ALL_ID && !result.axes[axis].collapsed) size[dimOf(axis)] = CELL * SLAB;
      }
      let opacity = 1;
      let outline = COLORS.outlineLit;
      let outlineOpacity = 0.16;
      if (role === ROLES.TOTAL) { outline = COLORS.outlineTotal; outlineOpacity = 0.6; }
      if (role === ROLES.CONTEXT) { opacity = 0.1; outline = COLORS.context; outlineOpacity = 0; }
      if (role === ROLES.GHOST) { opacity = 0; outline = COLORS.outlineGhost; outlineOpacity = 0.5; }
      if (role === ROLES.HIDDEN) { opacity = 0; outlineOpacity = 0; }
      if (focusId && cell.id === focusId) { outline = COLORS.outlineFocus; outlineOpacity = 1; }
      instances.push({
        id: cell.id, cell, role, kind: cell.kind, other: isOther,
        position: p, size: role === ROLES.GHOST ? [CELL, CELL, CELL] : size,
        color, opacity, outline: outline.slice(), outlineOpacity,
        interactive: isInteractive(role), hoverable: isHoverable(role),
      });
    });

    // Frames: slice plane (and its original slot), dice blocks (one per contiguous run of members).
    const frames = [];
    const pad = (SPACING - CELL) / 2 + 0.06;
    const extent = (lo, hi) => [lo - CELL / 2 - pad, hi + CELL / 2 + pad];
    const memberRange = axis => {
      const c = coords[axis];
      const members = result.axes[axis].members;
      return extent(c.map.get(members[0].id), c.map.get(members[c.n - 1].id));
    };
    if (slice) {
      for (const [at, kind] of [[slice.to, 'slice'], [slice.at, 'slot']]) {
        const box = [[0, 0], [0, 0], [0, 0]];
        for (const axis of AXES) box[dimOf(axis)] = axis === slice.axis ? extent(at, at) : memberRange(axis);
        frames.push({ kind, min: box.map(b => b[0]), max: box.map(b => b[1]) });
      }
    } else if (state.selection && state.selection.kind === 'dice') {
      const perAxis = AXES.map(axis => {
        const ids = (state.selection[axis] || []).map(memberRefId);
        const ax = result.axes[axis];
        if (!ids.length) return [[0, coords[axis].n - 1]];
        return runs(ids.map(id => ax.members.findIndex(m => m.id === id)).filter(i => i >= 0));
      });
      for (const rt of perAxis[0]) for (const rg of perAxis[1]) for (const rp of perAxis[2]) {
        const box = [[0, 0], [0, 0], [0, 0]];
        [rt, rg, rp].forEach((r, k) => {
          const axis = AXES[k];
          const members = result.axes[axis].members;
          box[dimOf(axis)] = extent(coords[axis].map.get(members[r[0]].id), coords[axis].map.get(members[r[1]].id));
        });
        frames.push({ kind: 'dice', min: box.map(b => b[0]), max: box.map(b => b[1]) });
      }
    }

    // Bounds, axis guides and labels (label anchors are resolved per camera by labelAnchor()).
    const lo = [0, 0, 0];
    const hi = [0, 0, 0];
    for (const axis of AXES) {
      const c = coords[axis];
      lo[dimOf(axis)] = Math.min(c.min, c.totalAt === null ? Infinity : c.totalAt) - CELL / 2;
      hi[dimOf(axis)] = Math.max(c.max, slice && slice.axis === axis ? slice.to : -Infinity) + CELL / 2;
    }
    const center = [0, 1, 2].map(d => (lo[d] + hi[d]) / 2);
    const size = Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]);
    const bounds = { min: lo, max: hi, center, size };

    const labels = [];
    for (const axis of AXES) {
      const d = dimOf(axis);
      const ax = result.axes[axis];
      const entries = ax.members.concat(ax.total && !ax.collapsed ? [ax.total] : []);
      for (const m of entries) {
        const full = memberLabel(index, axis, m.id);
        const text = m.description ? `${m.label} ${m.description.length > 14 ? m.description.slice(0, 13) + '…' : m.description}` : full;
        labels.push({ kind: m.kind === 'all' ? 'total' : (m.kind === 'other' ? 'other' : 'member'), axis, dim: d,
          id: m.id, text, full, at: along(axis, m.id) });
      }
      const levels = ax.collapsed ? 'All' : ax.levels.map(l => l[0].toUpperCase() + l.slice(1)).join(' + ');
      labels.push({ kind: 'title', axis, dim: d, id: 'title:' + axis, text: `${'XYZ'[d]} · ${AXIS_TITLES[axis]} (${levels})`, at: hi[d] + 1.2 });
    }
    const guides = [0, 1, 2].map(d => {
      const from = [lo[0] - 0.3, lo[1] - 0.3, lo[2] - 0.3];
      const to = from.slice();
      to[d] = hi[d] + 0.9;
      return { dim: d, from, to };
    });
    return { instances, frames, labels, guides, bounds, scale, outlineMissing: ctx.outlineMissing, axisOrder: order.slice() };
  }

  // ── transitions ─────────────────────────────────────────────────────────────

  const DURATION_MS = 560;

  function easeInOutCubic(t) {
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function props(inst) {
    return { position: inst.position.slice(), size: inst.size.slice(), color: inst.color.slice(), opacity: inst.opacity,
      outline: inst.outline.slice(), outlineOpacity: inst.outlineOpacity };
  }

  const scaled = (size, f) => size.map(v => v * f);

  /** Map coordinates of a cell in one result onto the related member IDs of another (same, ancestor, descendant or All). */
  function relatedCoords(coordsFrom, indexFrom, indexTo) {
    const out = {};
    for (const axis of AXES) {
      const id = coordsFrom[axis];
      const toAxis = indexTo.axes[axis];
      if (toAxis.byId.has(id)) { out[axis] = id; continue; }
      if (toAxis.collapsed) { out[axis] = ALL_ID; continue; }
      const m = memberOf(indexFrom, axis, id);
      const up = m && m.ancestors ? m.ancestors.slice().reverse().find(a => toAxis.byId.has(a)) : null;
      if (up) { out[axis] = up; continue; }
      if (id === ALL_ID || (indexFrom.axes[axis].collapsed)) {
        out[axis] = null; // a descendant: handled by the caller (one-to-many)
        continue;
      }
      return null;
    }
    return out;
  }

  function cellKey(coords) { return AXES.map(a => `${a}:${coords[a]}`).join('|'); }

  /**
   * Plan a transition from what is currently displayed (`current`: Map id -> props, possibly mid-animation)
   * to `next` (a scene). `hint` = {kind: 'pivot', from: [axes], to: [axes]} | {kind: 'hierarchy', prev, next} | {}.
   * Entering children start at their parent's position (drill-down); leaving children travel into their
   * parent (roll-up); everything else interpolates. The end state is exactly `next`.
   */
  function planTransition(current, currentScene, next, hint) {
    const items = [];
    const nextById = new Map(next.instances.map(i => [i.id, i]));
    let pivot = null;
    if (hint && hint.kind === 'pivot' && !hint.interrupted) pivot = pivotPath(hint.from, hint.to);
    let prevIndex = null;
    let nextIndex = null;
    if (hint && hint.kind === 'hierarchy' && hint.prevResult && hint.nextResult) {
      prevIndex = indexView(hint.prevResult);
      nextIndex = indexView(hint.nextResult);
    }
    const prevById = currentScene ? new Map(currentScene.instances.map(i => [i.id, i])) : new Map();

    for (const inst of next.instances) {
      const to = props(inst);
      const from = current.get(inst.id);
      if (from) {
        items.push({ id: inst.id, from, to, path: pivot, exit: false });
        continue;
      }
      let start = null;
      if (prevIndex && inst.kind === 'base') {
        const rel = relatedCoords(inst.cell.coords, nextIndex, prevIndex);
        if (rel && !Object.values(rel).includes(null)) {
          const parent = current.get(cellKey(rel));
          if (parent) start = { ...props(inst), position: parent.position.slice(), size: scaled(inst.size, 0.35), opacity: 0, outlineOpacity: 0 };
        }
      }
      if (!start) start = { ...to, size: scaled(to.size, 0.6), opacity: 0, outlineOpacity: 0 };
      items.push({ id: inst.id, from: start, to, path: null, exit: false });
    }
    for (const [id, from] of current) {
      if (nextById.has(id)) continue;
      let end = { ...from, size: scaled(from.size, 0.6), opacity: 0, outlineOpacity: 0 };
      const prevInst = prevById.get(id);
      if (prevIndex && prevInst && prevInst.kind === 'base') {
        const rel = relatedCoords(prevInst.cell.coords, prevIndex, nextIndex);
        if (rel && !Object.values(rel).includes(null)) {
          const target = nextById.get(cellKey(rel));
          if (target) end = { ...from, position: target.position.slice(), size: scaled(from.size, 0.35), opacity: 0, outlineOpacity: 0 };
        }
      }
      items.push({ id, from, to: end, path: pivot, exit: true });
    }
    return { items, duration: DURATION_MS };
  }

  /** Path for a pivot: a rigid rotation for 3-cycles, a flip about the diagonal for a swap. */
  function pivotPath(fromOrder, toOrder) {
    if (!fromOrder || !toOrder) return null;
    // newPos[d'] = oldPos[d] where fromOrder[d] === toOrder[d']
    const perm = [0, 1, 2].map(dNew => fromOrder.indexOf(toOrder[dNew]));
    const fixed = [0, 1, 2].filter(d => perm[d] === d);
    if (fixed.length === 3) return null;
    if (fixed.length === 1) {
      const [a, b] = [0, 1, 2].filter(d => d !== fixed[0]);
      return { kind: 'swap', a, b, fixed: fixed[0] };
    }
    return { kind: 'cycle', perm };
  }

  function rotateAboutDiagonal(v, angle) {
    // Rodrigues rotation about k = (1,1,1)/sqrt(3)
    const k = 1 / Math.sqrt(3);
    const c = Math.cos(angle);
    const s = Math.sin(angle);
    const dot = k * (v[0] + v[1] + v[2]);
    const cross = [k * (v[2] - v[1]), k * (v[0] - v[2]), k * (v[1] - v[0])];
    return [0, 1, 2].map(i => v[i] * c + cross[i] * s + k * dot * (1 - c));
  }

  function pathPosition(path, from, to, e) {
    if (!path) return [lerp(from[0], to[0], e), lerp(from[1], to[1], e), lerp(from[2], to[2], e)];
    if (path.kind === 'swap') {
      // Rigid half-turn about the diagonal of the swapped plane: the along-diagonal component stays,
      // the across-diagonal component turns through the third axis and comes out mirrored.
      const { a, b, fixed } = path;
      const d = (from[a] + from[b]) / 2;
      const n = (from[a] - from[b]) / 2;
      const ang = Math.PI * e;
      const out = [0, 0, 0];
      out[a] = d + n * Math.cos(ang);
      out[b] = d - n * Math.cos(ang);
      out[fixed] = from[fixed] + n * Math.SQRT2 * Math.sin(ang);
      const swapped = [0, 0, 0];
      swapped[a] = from[b];
      swapped[b] = from[a];
      swapped[fixed] = from[fixed];
      // blend in any simultaneous layout change so the path ends exactly on `to`
      return [0, 1, 2].map(i => out[i] + (to[i] - swapped[i]) * e);
    }
    // 3-cycle: rotate about the diagonal by +-120 degrees, choosing the sign that maps from -> to.
    const plus = rotateAboutDiagonal([1, 2, 3], 2 * Math.PI / 3);
    const target = [0, 1, 2].map(dNew => [1, 2, 3][path.perm[dNew]]);
    const sign = Math.abs(plus[0] - target[0]) + Math.abs(plus[1] - target[1]) < 1e-6 ? 1 : -1;
    const r = rotateAboutDiagonal(from, sign * 2 * Math.PI / 3 * e);
    const rotatedEnd = [0, 1, 2].map(dNew => from[path.perm[dNew]]);
    return [0, 1, 2].map(i => r[i] + (to[i] - rotatedEnd[i]) * e * e);
  }

  /** Interpolated props at progress t in [0, 1]. At t >= 1 the result is exactly `to` (no float residue). */
  function sampleItem(item, t) {
    if (t >= 1) return item.to;
    const e = easeInOutCubic(Math.max(0, t));
    return {
      position: pathPosition(item.path, item.from.position, item.to.position, e),
      size: [lerp(item.from.size[0], item.to.size[0], e), lerp(item.from.size[1], item.to.size[1], e),
        lerp(item.from.size[2], item.to.size[2], e)],
      color: mix(item.from.color, item.to.color, e),
      opacity: lerp(item.from.opacity, item.to.opacity, e),
      outline: mix(item.from.outline, item.to.outline, e),
      outlineOpacity: lerp(item.from.outlineOpacity, item.to.outlineOpacity, e),
    };
  }

  function sampleTransition(plan, t) {
    return plan.items.map(item => ({ id: item.id, exit: item.exit, props: sampleItem(item, t) }));
  }

  // ── picking (analytic ray / box intersection) ──────────────────────────────

  function rayBox(origin, dir, center, half) {
    let tmin = -Infinity;
    let tmax = Infinity;
    for (let i = 0; i < 3; i += 1) {
      const lo = center[i] - half[i];
      const hi = center[i] + half[i];
      if (Math.abs(dir[i]) < 1e-12) {
        if (origin[i] < lo || origin[i] > hi) return null;
      } else {
        let t1 = (lo - origin[i]) / dir[i];
        let t2 = (hi - origin[i]) / dir[i];
        if (t1 > t2) { const tmp = t1; t1 = t2; t2 = tmp; }
        tmin = Math.max(tmin, t1);
        tmax = Math.min(tmax, t2);
        if (tmin > tmax) return null;
      }
    }
    return tmax < 0 ? null : Math.max(tmin, 0);
  }

  /** Nearest interactive instance hit by the ray; ghosts only when no data cell is hit. */
  function pick(scene, origin, dir) {
    let best = null;
    let ghost = null;
    for (const inst of scene.instances) {
      if (!inst.hoverable) continue;
      const t = rayBox(origin, dir, inst.position, inst.size.map(v => v / 2));
      if (t === null) continue;
      if (inst.interactive) { if (!best || t < best.t) best = { inst, t }; }
      else if (!ghost || t < ghost.t) ghost = { inst, t };
    }
    return (best || ghost || { inst: null }).inst;
  }

  return {
    AXES, ALL_ID, OTHER_ID, ROLES, AXIS_TITLES, MEASURE_LABELS, COLORS, CELL, SPACING, DURATION_MS,
    roundDecimal, groupThousands, formatMoney, formatQuantity, formatCount, formatMeasure, measureNumber,
    indexView, memberOf, memberLabel, memberRefId, inSelection, inFocus, cellRole, outlineMissing, GHOST_LIMIT,
    isInteractive, isHoverable,
    rampColor, colorPosition, layoutScene, labelAnchor, planTransition, sampleTransition, sampleItem, pivotPath, pathPosition,
    easeInOutCubic, rayBox, pick, cellKey, relatedCoords,
  };
}));
