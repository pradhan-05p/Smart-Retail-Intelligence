'use strict';
// Unit tests of the browser core (roles, layout, transitions, picking, formatting): node --test tests/js
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const Core = require(path.join(__dirname, '..', '..', 'src', 'app', 'static', 'olap', 'olap-core.js'));
const { makeResult, makeState, member } = require('./fixtures.cjs');

const { ROLES } = Core;
const roleOf = (result, state, id) => {
  const index = Core.indexView(result);
  const cell = result.cells.find(c => c.id === id);
  return Core.cellRole(cell, { selection: state.selection, focus: state.focus, hideContext: state.hide_context, index });
};
const idOf = (t, g, p) => `time:${t}|geo:${g}|product:${p}`;

// ── formatting ─────────────────────────────────────────────────────────────

test('decimal strings are rounded exactly (half away from zero), never through floats', () => {
  assert.equal(Core.roundDecimal('17374804.268000', 2), '17374804.27');
  assert.equal(Core.roundDecimal('0.004999', 2), '0.00');
  assert.equal(Core.roundDecimal('0.005', 2), '0.01');
  // floor(x*100 + 0.5): exact negative halves round toward +inf (DECISION.md money policy).
  assert.equal(Core.roundDecimal('-0.005', 2), '0.00');
  assert.equal(Core.roundDecimal('-1.005', 2), '-1.00');
  assert.equal(Core.roundDecimal('-10.125', 2), '-10.12');
  assert.equal(Core.roundDecimal('-2.675000', 2), '-2.67');
  assert.equal(Core.roundDecimal('-2.675001', 2), '-2.68');
  assert.equal(Core.roundDecimal('-0.004', 2), '0.00');
  assert.equal(Core.roundDecimal('999.995', 2), '1000.00');
  assert.equal(Core.roundDecimal('1.015', 2), '1.02');           // a float would give 1.01
  assert.equal(Core.roundDecimal('123456789012345.675', 2), '123456789012345.68');
  assert.equal(Core.formatMoney('-1234.5'), '-1,234.50');          // no currency metadata → neutral
  assert.equal(Core.formatMoney('-1234.5', '$'), '-$1,234.50');
  assert.equal(Core.formatMoney(null), '—');
  assert.equal(Core.formatQuantity('10513952'), '10,513,952');
  assert.equal(Core.formatQuantity('2.5000'), '2.5');
  assert.equal(Core.formatCount(36969), '36,969');
});

test('member ids match the server implementation (src/olap/hierarchy.py)', () => {
  const id = (key) => Core.memberRefId({ level: 'product', key });
  assert.equal(id('A|B'), 'product=A%7CB');
  assert.equal(id('a=b'), 'product=a%3Db');
  assert.equal(id('100%'), 'product=100%25');
  assert.equal(id('~other'), 'product=%7Eother');
  assert.equal(id('tab\there'), 'product=tab%09here');
  assert.equal(Core.memberRefId({ level: 'country', key: null }), 'country=~null');
});

// ── roles ──────────────────────────────────────────────────────────────────

test('no focus: observed base cells are LIT, missing ones GHOST, totals TOTAL', () => {
  const r = makeResult({ showTotals: true });
  const s = makeState({ show_totals: true });
  const roles = r.cells.map(c => roleOf(r, s, c.id));
  r.cells.forEach((c, i) => {
    if (!c.observed) assert.equal(roles[i], ROLES.GHOST);
    else assert.equal(roles[i], c.kind === 'base' ? ROLES.LIT : ROLES.TOTAL);
  });
  // an observed zero is data (LIT), not a ghost
  const zero = r.cells.find(c => c.revenue === '0.000000');
  assert.equal(roleOf(r, s, zero.id), ROLES.LIT);
});

test('slice: the plane is active, the rest context; hide_context hides it; missing outside is hidden', () => {
  const r = makeResult({ showTotals: true });
  const s = makeState({ show_totals: true, selection: { kind: 'slice', axis: 'geo', member: { level: 'country', key: 'France' } } });
  for (const c of r.cells) {
    const role = roleOf(r, s, c.id);
    const inPlane = c.coords.geo === 'country=France';
    if (!inPlane) assert.equal(role, c.observed ? ROLES.CONTEXT : ROLES.HIDDEN, c.id);
    else if (!c.observed) assert.equal(role, ROLES.GHOST);
    else assert.equal(role, c.kind === 'base' ? ROLES.LIT : ROLES.TOTAL);
  }
  const hidden = { ...s, hide_context: true };
  for (const c of r.cells) if (c.coords.geo !== 'country=France') assert.equal(roleOf(r, hidden, c.id), ROLES.HIDDEN);
});

test('dice: only cells inside every member set are active', () => {
  const r = makeResult();
  const s = makeState({ selection: { kind: 'dice', time: [{ level: 'year', key: '2010' }],
    product: [{ level: 'product', key: 'A' }, { level: 'product', key: 'B' }], geo: [] } });
  for (const c of r.cells) {
    const inside = c.coords.time === 'year=2010' && c.coords.product !== '~other';
    const role = roleOf(r, s, c.id);
    if (inside) assert.ok(role === ROLES.LIT || role === ROLES.GHOST, c.id);
    else assert.ok(role === ROLES.CONTEXT || role === ROLES.HIDDEN, c.id);
  }
});

test('drill focus: the drilled member\'s children are active, siblings are context', () => {
  const time = [
    member('time', 'quarter', '2010-Q1', 0, { ancestors: ['year=2010'], parent_id: 'year=2010' }),
    member('time', 'quarter', '2010-Q2', 1, { ancestors: ['year=2010'], parent_id: 'year=2010' }),
    member('time', 'year', '2011', 2),
  ];
  const r = makeResult({ timeMembers: time });
  const s = makeState({ expanded: { time: ['2010'], geo: [], product: [] },
    focus: { kind: 'drill', axis: 'time', member: { level: 'year', key: '2010' } } });
  for (const c of r.cells) {
    const role = roleOf(r, s, c.id);
    if (c.coords.time === 'year=2011') assert.ok(role === ROLES.CONTEXT || role === ROLES.HIDDEN);
    else assert.ok(role === ROLES.LIT || role === ROLES.GHOST);
  }
});

test('cell focus: a total focuses the cells it adds up; a base cell focuses itself', () => {
  const r = makeResult({ showTotals: true });
  const target = { time: '~all', geo: 'country=France', product: 'product=A' };
  const s = makeState({ show_totals: true, focus: { kind: 'cell', cell: target } });
  for (const c of r.cells) {
    const role = roleOf(r, s, c.id);
    const contributor = c.kind === 'base' && c.coords.geo === 'country=France' && c.coords.product === 'product=A';
    if (c.id === idOf('~all', 'country=France', 'product=A')) assert.equal(role, ROLES.TOTAL);
    else if (contributor) assert.ok(role === ROLES.LIT || role === ROLES.GHOST);
    else assert.ok(role === ROLES.CONTEXT || role === ROLES.HIDDEN, c.id);
  }
  const base = r.cells.find(c => c.kind === 'base' && c.observed);
  const s2 = makeState({ show_totals: true, focus: { kind: 'cell', cell: base.coords } });
  const lit = r.cells.filter(c => roleOf(r, s2, c.id) === ROLES.LIT);
  assert.deepEqual(lit.map(c => c.id), [base.id]);
});

test('sparse cubes: missing combinations are outlined only up to the ghost limit', () => {
  const r = makeResult();
  const missing = r.cells.find(c => !c.observed);
  const index = Core.indexView(r);
  assert.equal(Core.cellRole(missing, { index, outlineMissing: true }), ROLES.GHOST);
  assert.equal(Core.cellRole(missing, { index, outlineMissing: false }), ROLES.HIDDEN);
  const many = { ...r, cells: [] };
  for (let i = 0; i <= Core.GHOST_LIMIT; i += 1) many.cells.push({ ...missing, id: `m${i}` });
  assert.equal(Core.outlineMissing(many, { index: Core.indexView(many) }), false);
  assert.equal(Core.outlineMissing(r, { index }), true);
  const scene = Core.layoutScene(many, makeState());
  assert.ok(scene.instances.every(i => i.role === ROLES.HIDDEN) && scene.outlineMissing === false);
});

test('interactivity follows the role', () => {
  assert.ok(Core.isInteractive(ROLES.LIT) && Core.isInteractive(ROLES.TOTAL));
  assert.ok(!Core.isInteractive(ROLES.CONTEXT) && !Core.isInteractive(ROLES.GHOST) && !Core.isInteractive(ROLES.HIDDEN));
  assert.ok(Core.isHoverable(ROLES.GHOST) && !Core.isHoverable(ROLES.CONTEXT) && !Core.isHoverable(ROLES.HIDDEN));
});

// ── layout ─────────────────────────────────────────────────────────────────

const byId = scene => new Map(scene.instances.map(i => [i.id, i]));

test('layout is deterministic and pivot permutes coordinates', () => {
  const r = makeResult({ showTotals: true });
  const s = makeState({ show_totals: true });
  const a = Core.layoutScene(r, s);
  assert.deepEqual(Core.layoutScene(r, s), a);
  const p = Core.layoutScene(r, { ...s, axis_order: ['geo', 'product', 'time'] });
  const pa = byId(a);
  for (const inst of p.instances) {
    const before = pa.get(inst.id).position;
    // time was X (0) and is now Z (2); geo Y -> X; product Z -> Y
    assert.deepEqual([inst.position[2], inst.position[0], inst.position[1]], before);
  }
  assert.equal(p.instances.length, a.instances.length);
});

test('slice pulls the plane out and clearing restores exact positions', () => {
  const r = makeResult();
  const s0 = makeState();
  const base = byId(Core.layoutScene(r, s0));
  const sl = Core.layoutScene(r, { ...s0, selection: { kind: 'slice', axis: 'geo', member: { level: 'country', key: null } } });
  const maxGeo = Math.max(...[...base.values()].map(i => i.position[1]));
  for (const inst of sl.instances) {
    if (inst.cell.coords.geo === 'country=~null') assert.ok(inst.position[1] > maxGeo);
    else assert.deepEqual(inst.position, base.get(inst.id).position);
  }
  assert.deepEqual(sl.frames.map(f => f.kind), ['slice', 'slot']);
  const back = byId(Core.layoutScene(r, s0));
  for (const [id, inst] of back) assert.deepEqual(inst.position, base.get(id).position);
});

test('dice frames follow contiguous member runs; totals sit beyond the first member', () => {
  const r = makeResult({ showTotals: true });
  const d = Core.layoutScene(r, makeState({ show_totals: true, selection: { kind: 'dice', time: [{ level: 'year', key: '2010' }],
    product: [{ level: 'product', key: 'A' }, { level: 'product', key: 'B' }], geo: [] } }));
  assert.equal(d.frames.length, 1);
  const split = Core.layoutScene(r, makeState({ selection: { kind: 'dice', time: [{ level: 'year', key: '2010' }, { level: 'year', key: '2011' }],
    product: [{ level: 'product', key: 'A' }], geo: [{ level: 'country', key: 'France' }] } }));
  assert.equal(split.frames.length, 1);
  const years = makeResult({ timeMembers: ['2010', '2011', '2012'].map((y, i) => member('time', 'year', y, i)) });
  const noncontiguous = Core.layoutScene(years, makeState({ selection: { kind: 'dice', geo: [],
    time: [{ level: 'year', key: '2010' }, { level: 'year', key: '2012' }], product: [{ level: 'product', key: 'A' }] } }));
  assert.equal(noncontiguous.frames.length, 2);  // members keep their positions; one boundary per block
  const gap = noncontiguous.instances.find(i => i.cell.coords.time === 'year=2011' && i.cell.coords.product === 'product=A');
  assert.ok(gap.role === ROLES.CONTEXT || gap.role === ROLES.HIDDEN);
  for (const f of noncontiguous.frames) assert.ok(!(gap.position[0] > f.min[0] && gap.position[0] < f.max[0]));
  const total = d.instances.find(i => i.kind === 'grand_total');
  const bases = d.instances.filter(i => i.kind === 'base');
  for (let k = 0; k < 3; k += 1) assert.ok(total.position[k] < Math.min(...bases.map(b => b.position[k])));
  const slab = d.instances.find(i => i.kind === 'subtotal' && i.cell.coords.product === '~all' && i.cell.coords.time !== '~all');
  assert.ok(slab.size[2] < slab.size[0]); // a subtotal over products is a thin slab across Z
});

test('labels: every member, total and axis title has one', () => {
  const r = makeResult({ showTotals: true });
  const scene = Core.layoutScene(r, makeState({ show_totals: true }));
  const want = ['time', 'geo', 'product'].reduce((n, a) => n + r.axes[a].members.length + 1 + 1, 0);
  assert.equal(scene.labels.length, want);
  const p = scene.labels.find(l => l.id === 'product=A');
  assert.match(p.text, /^A ALPHA ITEM/);
  const anchor = Core.labelAnchor(p, scene.bounds, [20, 20, 20]);
  assert.ok(anchor.every(Number.isFinite));
});

// ── transitions ────────────────────────────────────────────────────────────

function display(scene) {
  return new Map(scene.instances.filter(i => i.role !== ROLES.HIDDEN).map(i => [i.id, {
    position: i.position.slice(), size: i.size.slice(), color: i.color.slice(), opacity: i.opacity,
    outline: i.outline.slice(), outlineOpacity: i.outlineOpacity }]));
}

test('transitions end exactly on the target scene, also when interrupted (no drift)', () => {
  const r = makeResult({ showTotals: true });
  let rnd = 12345;
  const rand = () => { rnd = (rnd * 1103515245 + 12345) % 2147483648; return rnd / 2147483648; };
  const orders = [['time', 'geo', 'product'], ['geo', 'time', 'product'], ['product', 'geo', 'time'], ['time', 'product', 'geo']];
  const selections = [null, { kind: 'slice', axis: 'geo', member: { level: 'country', key: 'France' } },
    { kind: 'dice', time: [{ level: 'year', key: '2011' }], product: [{ level: 'product', key: 'B' }], geo: [] }];
  let current = new Map();
  let currentScene = null;
  let target = null;
  for (let step = 0; step < 60; step += 1) {
    const prevOrder = target ? target.axisOrder : null;
    const state = makeState({ axis_order: orders[Math.floor(rand() * orders.length)], show_totals: rand() < 0.5,
      selection: selections[Math.floor(rand() * selections.length)], height_mode: rand() < 0.5 ? 'uniform' : 'sqrt' });
    const result = state.show_totals ? r : makeResult();
    target = Core.layoutScene(result, state);
    const hint = prevOrder && prevOrder.join() !== state.axis_order.join() ? { kind: 'pivot', from: prevOrder, to: state.axis_order } : {};
    const plan = Core.planTransition(current, currentScene, target, hint);
    const t = rand() < 0.3 ? 1 : rand();               // often interrupt mid-way
    current = new Map(Core.sampleTransition(plan, t).filter(x => !x.exit || t < 1).map(x => [x.id, x.props]));
    currentScene = target;
  }
  const plan = Core.planTransition(current, currentScene, target, {});
  const done = new Map(Core.sampleTransition(plan, 1).filter(x => !x.exit).map(x => [x.id, x.props]));
  const want = display(target);
  for (const [id, props] of want) assert.deepEqual(done.get(id), props, id);
});

test('pivot paths start and end on the exact coordinates', () => {
  for (const [from, to] of [[['time', 'geo', 'product'], ['geo', 'time', 'product']],
    [['time', 'geo', 'product'], ['product', 'time', 'geo']], [['time', 'geo', 'product'], ['geo', 'product', 'time']]]) {
    const path = Core.pivotPath(from, to);
    assert.ok(path);
    const p0 = [1.5, -2, 3.25];
    const p1 = to.map(a => p0[from.indexOf(a)]);
    const start = Core.pathPosition(path, p0, p1, 0);
    const end = Core.pathPosition(path, p0, p1, 1);
    start.forEach((v, k) => assert.ok(Math.abs(v - p0[k]) < 1e-9));
    end.forEach((v, k) => assert.ok(Math.abs(v - p1[k]) < 1e-9, `${path.kind} ${end} vs ${p1}`));
    let prev = start;
    for (let i = 1; i <= 50; i += 1) {   // continuous: no jumps along the way
      const p = Core.pathPosition(path, p0, p1, i / 50);
      assert.ok(Math.hypot(p[0] - prev[0], p[1] - prev[1], p[2] - prev[2]) < 0.6);
      prev = p;
    }
  }
});

test('drill-down children start at their parent; roll-up children travel into it', () => {
  const years = makeResult();
  const time = [member('time', 'quarter', '2010-Q1', 0, { ancestors: ['year=2010'] }), member('time', 'year', '2011', 1)];
  const drilled = makeResult({ timeMembers: time });
  const s = makeState();
  const a = Core.layoutScene(years, s);
  const b = Core.layoutScene(drilled, { ...s, expanded: { time: ['2010'], geo: [], product: [] } });
  const plan = Core.planTransition(display(a), a, b, { kind: 'hierarchy', prevResult: years, nextResult: drilled });
  const child = plan.items.find(i => i.id === 'time:quarter=2010-Q1|geo:country=France|product:product=A');
  assert.deepEqual(child.from.position, display(a).get('time:year=2010|geo:country=France|product:product=A').position);
  const back = Core.planTransition(display(b), b, a, { kind: 'hierarchy', prevResult: drilled, nextResult: years });
  const leaving = back.items.find(i => i.id === child.id);
  assert.ok(leaving.exit);
  assert.deepEqual(leaving.to.position, display(a).get('time:year=2010|geo:country=France|product:product=A').position);
});

// ── picking ────────────────────────────────────────────────────────────────

test('picking hits the nearest interactive cell and ignores context', () => {
  const r = makeResult();
  const scene = Core.layoutScene(r, makeState());
  const target = scene.instances.find(i => i.role === ROLES.LIT);
  const origin = [target.position[0], target.position[1], 50];
  const hit = Core.pick(scene, origin, [0, 0, -1]);
  assert.ok(hit && hit.interactive && hit.position[0] === target.position[0] && hit.position[1] === target.position[1]);
  const sliced = Core.layoutScene(r, makeState({ selection: { kind: 'slice', axis: 'geo', member: { level: 'country', key: null } } }));
  const ctxCell = sliced.instances.find(i => i.role === ROLES.CONTEXT);
  const miss = Core.pick({ instances: sliced.instances.filter(i => i.role === ROLES.CONTEXT) },
    [ctxCell.position[0], ctxCell.position[1], 50], [0, 0, -1]);
  assert.equal(miss, null);
  const ghost = scene.instances.find(i => i.role === ROLES.GHOST);
  const g = Core.pick({ instances: [ghost] }, [ghost.position[0], ghost.position[1], 50], [0, 0, -1]);
  assert.equal(g, ghost);
});
