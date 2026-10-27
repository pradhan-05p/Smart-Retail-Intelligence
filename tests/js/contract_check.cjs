'use strict';
// Feeds real API responses (written by tests/test_olap_frontend.py) through the browser core.
// Usage: node tests/js/contract_check.cjs <cases.json>   (exit code 1 on any failure)
const fs = require('node:fs');
const path = require('node:path');
const Core = require(path.join(__dirname, '..', '..', 'src', 'app', 'static', 'olap', 'olap-core.js'));

const cases = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const failures = [];
const summary = [];

function fail(name, msg) { failures.push(`${name}: ${msg}`); }

for (const { name, state, result } of cases) {
  const scene = Core.layoutScene(result, state);
  const counts = {};
  scene.instances.forEach(i => { counts[i.role] = (counts[i.role] || 0) + 1; });
  summary.push({ name, counts, frames: scene.frames.length, labels: scene.labels.length });

  if (scene.instances.length !== result.cells.length) fail(name, 'one instance per cell expected');
  for (const inst of scene.instances) {
    if (!inst.position.every(Number.isFinite) || !inst.size.every(v => v > 0)) fail(name, `bad geometry for ${inst.id}`);
    if (inst.cell.observed === false && (inst.role === 'LIT' || inst.role === 'TOTAL')) fail(name, `missing cell drawn filled: ${inst.id}`);
  }
  // Member ids computed in the browser must equal the server's ids (selection membership).
  if (state.selection) {
    for (const axis of Core.AXES) {
      const refs = state.selection.kind === 'slice' ? (state.selection.axis === axis ? [state.selection.member] : []) : (state.selection[axis] || []);
      const browser = refs.map(Core.memberRefId).sort();
      const server = (result.selection.members[axis] || []).slice().sort();
      if (JSON.stringify(browser) !== JSON.stringify(server)) fail(name, `member id mismatch on ${axis}: ${browser} vs ${server}`);
    }
    for (const inst of scene.instances) {
      if (inst.role !== 'LIT') continue;
      if (!Core.inSelection(inst.cell, state.selection)) fail(name, `LIT cell outside the selection: ${inst.id}`);
    }
    const lit = scene.instances.filter(i => i.role === 'LIT').length;
    const expected = result.selection.cells_sum.cells;
    if (!state.focus && lit !== expected) fail(name, `LIT cells ${lit} != observed selected cells ${expected}`);
  }
  if (state.focus && state.focus.kind === 'drill') {
    const parent = Core.memberRefId(state.focus.member);
    const index = Core.indexView(result);
    for (const inst of scene.instances) {
      if (inst.role !== 'LIT') continue;
      const m = Core.memberOf(index, 'time', inst.cell.coords.time);
      if (!m || !m.ancestors.includes(parent)) fail(name, `LIT cell outside the drilled member: ${inst.id}`);
    }
  }
  if (state.focus && state.focus.kind === 'cell') {
    const totalsLit = scene.instances.filter(i => i.role === 'TOTAL');
    if (totalsLit.length !== 1) fail(name, `exactly the focused total should stay TOTAL, got ${totalsLit.length}`);
  }
  if (!state.selection && !state.focus) {
    const active = scene.instances.filter(i => i.role === 'LIT').length;
    const observedBase = result.cells.filter(c => c.kind === 'base' && c.observed).length;
    if (active !== observedBase) fail(name, `with no focus every observed base cell is LIT (${active} vs ${observedBase})`);
  }
  if (state.hide_context && scene.instances.some(i => i.role === 'CONTEXT')) fail(name, 'context visible although hidden');
  const labelIds = new Set(scene.labels.map(l => `${l.axis}|${l.id}`));
  for (const axis of Core.AXES) {
    for (const m of result.axes[axis].members) if (!labelIds.has(`${axis}|${m.id}`)) fail(name, `no label for ${axis} ${m.id}`);
  }
  if (state.show_totals) {
    if (!scene.instances.some(i => i.role === 'TOTAL' || i.kind !== 'base')) fail(name, 'no total cells drawn');
  }
}

process.stdout.write(JSON.stringify({ failures, summary }) + '\n');
process.exit(failures.length ? 1 : 0);
