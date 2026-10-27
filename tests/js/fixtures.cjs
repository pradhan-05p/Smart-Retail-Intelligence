'use strict';
// A small, hand-written query result that follows the documented contract (contract_version 1):
// time {2010, 2011}, geo {France, Unknown country}, product {A, B, Other(3)}.

const AXES = ['time', 'geo', 'product'];

function member(axis, level, key, i, extra) {
  const esc = key === null ? '~null' : key;
  return {
    id: `${level}=${esc}`, kind: 'member', axis, level, key, label: key === null ? 'Unknown country' : key, index: i,
    rank: i + 1, pinned: false, observed: true, ancestors: [], parent_id: '~all', can_drill: axis === 'time',
    unknown: key === null, description: null, count: null, ...(extra || {}),
  };
}

function other(axis, i, count) {
  return { id: '~other', kind: 'other', axis, level: null, key: null, label: `Other (${count})`, index: i, count,
    rank: null, pinned: false, observed: true, ancestors: [], parent_id: '~all', can_drill: false, unknown: false, description: null };
}

function cellId(coords) { return AXES.map(a => `${a}:${coords[a]}`).join('|'); }

function makeResult(options) {
  const opts = { showTotals: false, timeMembers: null, ...(options || {}) };
  const time = opts.timeMembers || [member('time', 'year', '2010', 0), member('time', 'year', '2011', 1)];
  const axes = {
    time: { axis: 'time', title: 'Time', base_level: 'year', levels: [...new Set(time.map(m => m.level))], collapsed: false,
      top_n: 12, member_count: time.length, visible_count: time.length, other_count: 0, pinned_count: 0, members: time, total: null },
    geo: { axis: 'geo', title: 'Geography', base_level: 'country', levels: ['country'], collapsed: false, top_n: 8, member_count: 2,
      visible_count: 2, other_count: 0, pinned_count: 0,
      members: [member('geo', 'country', 'France', 0), member('geo', 'country', null, 1)], total: null },
    product: { axis: 'product', title: 'Product', base_level: 'product', levels: ['product'], collapsed: false, top_n: 2,
      member_count: 5, visible_count: 2, other_count: 3, pinned_count: 0,
      members: [member('product', 'product', 'A', 0, { description: 'ALPHA ITEM' }), member('product', 'product', 'B', 1), other('product', 2, 3)],
      total: null },
  };
  if (opts.showTotals) {
    for (const a of AXES) {
      axes[a].total = { id: '~all', kind: 'all', axis: a, level: 'all', key: null, label: `All ${a}`, index: axes[a].members.length };
    }
  }
  const cells = [];
  let n = 0;
  const values = (seed) => ({ revenue: `${(seed * 13.5).toFixed(6)}`, quantity: String(seed * 3), invoices: seed, lines: seed + 1 });
  for (const t of time) for (const g of axes.geo.members) for (const p of axes.product.members) {
    const coords = { time: t.id, geo: g.id, product: p.id };
    n += 1;
    let cell = { id: cellId(coords), kind: 'base', coords, observed: true, ...values(n) };
    if (n === 4) cell = { ...cell, observed: false, revenue: null, quantity: null, invoices: null, lines: 0 };
    if (n === 5) cell = { ...cell, revenue: '0.000000', quantity: '0', invoices: 2, lines: 2 };
    if (n === 6) cell = { ...cell, revenue: '-4.500000', quantity: '-1', invoices: 1, lines: 1 };
    cells.push(cell);
  }
  if (opts.showTotals) {
    const lists = AXES.map(a => axes[a].members.map(m => m.id).concat(['~all']));
    for (const t of lists[0]) for (const g of lists[1]) for (const p of lists[2]) {
      const coords = { time: t, geo: g, product: p };
      const all = AXES.filter(a => coords[a] === '~all').length;
      if (!all) continue;
      n += 1;
      cells.push({ id: cellId(coords), kind: all === 3 ? 'grand_total' : 'subtotal', coords, observed: true, ...values(n) });
    }
  }
  return {
    contract_version: 1, measure: 'revenue', axes, cells, query_key: 'k',
    totals: { revenue: '999.000000', quantity: '99', invoices: 9, lines: 99 },
    value_range: { measure: 'revenue', base: { min: '-4.500000', max: '162.000000', count: 11 }, other: null, subtotal: null },
    grid: { grouped_axes: AXES, shape: { time: time.length, geo: 2, product: 3 }, base_cells: time.length * 6, observed: time.length * 6 - 1,
      missing: 1, total_cells: 0, totals_included: opts.showTotals },
  };
}

function makeState(overrides) {
  return {
    schema_version: 1, dataset_id: 'ds_0123456789ab', levels: { time: 'year', geo: 'country', product: 'product' },
    expanded: { time: [], geo: [], product: [] }, customers: [], selection: null, focus: null,
    axis_order: ['time', 'geo', 'product'], measure: 'revenue', show_totals: false,
    top_n: { time: 12, geo: 8, product: 2 }, height_mode: 'uniform', hide_context: false, ...(overrides || {}),
  };
}

module.exports = { makeResult, makeState, member, cellId, AXES };
