"""
Headless-browser test of the 3D OLAP cube (optional, manual - like tests/ui_smoke.py).

Starts the API on a free port with every writable path in a temporary directory,
loads two fixture datasets (tests/olap_fixtures.py) through the normal ingestion API,
and drives the real dashboard through the Chrome DevTools Protocol:

* empty state before a dataset is selected (no cells, no members, no totals);
* the cube renders the selected dataset: KPIs/table/integrity equal the API values;
* hover tooltip and click-to-focus with real pointer events; empty-space click and Esc
  clear the focus; context cells are not interactive;
* roll-up, drill-down, slice, dice, pivot and CUBE through the actual controls,
  undo/redo, clearing a slice and pivoting back restore the exact cell positions;
* switching datasets shows only the new dataset's data;
* a stress run of randomised operations (some dispatched mid-animation), then a reset:
  positions return exactly to the initial layout, GPU resources do not grow, no
  console errors or uncaught exceptions; frame times are measured, not assumed;
* rendering stops while the tab is hidden.

    python tests/ui_cube.py [--browser PATH] [--steps 60] [--keep]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import websockets  # noqa: E402

from olap_fixtures import alpha_rows, beta_rows, to_csv  # noqa: E402
from ui_smoke import CDP, TEXT, VIS, Checks, _force_remove, find_browser, free_port, http_json  # noqa: E402

REPO = HERE.parent

SETTLED = ("(() => { const d = OlapApp.debugSnapshot(); return Boolean(d.store && d.store.status === 'ready' && !d.store.pending"
           " && d.renderer && d.renderer.ok && !d.renderer.animating); })()")

RANDOM_OP_JS = r"""
(seed) => {
  let x = seed >>> 0;
  const rnd = () => { x = (Math.imul(x, 1664525) + 1013904223) >>> 0; return x / 4294967296; };
  const pick = (a) => a[Math.floor(rnd() * a.length)];
  const s = OlapApp.getState();
  const st = s.state, r = s.result, AX = ['time', 'geo', 'product'];
  const sel = st.selection;
  const selAxes = !sel ? [] : (sel.kind === 'slice' ? [sel.axis] : AX.filter(a => (sel[a] || []).length));
  const mem = (a) => r.axes[a].members.filter(m => m.kind === 'member');
  const ref = (m) => ({ level: m.level, key: m.key });
  const open = AX.filter(a => !r.axes[a].collapsed);
  const geoOk = s.meta.capabilities.geo.available;
  const ops = [];
  for (const a of AX) {
    if (selAxes.includes(a) || (a === 'geo' && !geoOk)) continue;
    const ax = r.axes[a];
    if (!ax.collapsed || (a === 'time' && st.expanded.time.length)) ops.push({ op: 'rollup', axis: a });
    const lv = { time: ['all', 'year', 'quarter', 'month', 'day'], geo: ['all', 'country'], product: ['all', 'product'] }[a];
    if (lv.indexOf(st.levels[a]) < lv.length - 1) ops.push({ op: 'drilldown', axis: a });
    const d = mem(a).find(m => m.can_drill);
    if (d) ops.push({ op: 'drilldown', axis: a, member: ref(d) });
  }
  for (const a of open) if (mem(a).length) ops.push({ op: 'slice', axis: a, member: ref(pick(mem(a))) });
  if (open.length >= 2) {
    const two = [...open].sort(() => rnd() - 0.5).slice(0, 2);
    const op = { op: 'dice' };
    for (const a of two) op[a] = [...mem(a)].sort(() => rnd() - 0.5).slice(0, 1 + Math.floor(rnd() * 3)).map(ref);
    ops.push(op);
  }
  if (sel) ops.push({ op: 'clear_selection' }, { op: 'clear_selection' });
  ops.push({ op: 'pivot', swap: [...AX].sort(() => rnd() - 0.5).slice(0, 2) }, { op: 'pivot', rotate: pick(['forward', 'backward']) });
  ops.push({ op: 'cube', show_totals: !st.show_totals });
  const obs = r.cells.filter(c => c.observed);
  if (obs.length) ops.push({ op: 'focus_cell', cell: pick(obs).coords });
  if (st.focus) ops.push({ op: 'clear_focus' });
  ops.push({ op: 'set_measure', measure: pick(['revenue', 'quantity', 'invoices']) });
  ops.push({ op: 'set_top_n', [pick(AX)]: 2 + Math.floor(rnd() * 10) });
  ops.push({ op: 'set_view', height_mode: pick(['uniform', 'linear', 'sqrt', 'log']), hide_context: rnd() < 0.5 });
  return pick(ops);
}
"""

POSITIONS_JS = ("(() => Object.fromEntries([...OlapApp.renderer().displayed()]"
                ".map(([k, v]) => [k, v.position.map(n => Math.round(n * 1e6) / 1e6)])))()")


async def settle(cdp, timeout=60):
    await cdp.wait_for(SETTLED, "cube settled", timeout)


async def ui_click(cdp, selector):
    ok = await cdp.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); if (!e || e.disabled) return false; e.click(); return true; }})()")
    if not ok:
        raise AssertionError(f"control not clickable: {selector}")


async def select_value(cdp, selector, value):
    await cdp.js(f"(() => {{ const e = document.querySelector({json.dumps(selector)}); e.value = {json.dumps(value)};"
                 " e.dispatchEvent(new Event('change', {bubbles: true})); })()")


async def mouse(cdp, kind, x, y):
    params = {"type": kind, "x": x, "y": y, "button": "left" if kind != "mouseMoved" else "none", "clickCount": 1 if kind != "mouseMoved" else 0}
    if kind == "mouseMoved":
        params.pop("clickCount")
    await cdp.send("Input.dispatchMouseEvent", **params)


async def lit_point(cdp):
    """Viewport coordinates of the centre of an interactive cell, and its id."""
    return await cdp.js("""(() => { document.querySelector('#olap-viewport').scrollIntoView({block: 'center'});
      const r = OlapApp.renderer(); const rect = r.renderer.domElement.getBoundingClientRect();
      const cands = window.__olapScene.instances.filter(i => i.interactive && i.kind === 'base');
      for (const inst of cands) {
        const v = new THREE.Vector3(...inst.position).project(r.camera);
        const x = rect.left + (v.x + 1) / 2 * rect.width, y = rect.top + (1 - v.y) / 2 * rect.height;
        if (x > rect.left + 30 && x < rect.right - 30 && y > rect.top + 30 && y < rect.bottom - 30) return {x, y, id: inst.id};
      }
      return null; })()""")


async def scenario(cdp: CDP, base: str, checks: Checks, steps: int):
    api = f"{base}/api"

    def load(rows, name):
        status, staged = http_json("POST", f"{api}/datasets/uploads?filename={name}", to_csv(rows).encode(), "text/csv")
        assert status == 201, staged
        ds = staged["dataset"]["dataset_id"]
        status, job = http_json("POST", f"{api}/datasets/{ds}/ingest",
                                json.dumps({"mapping": staged["inspection"]["mapping"]["suggested"]}).encode())
        while job["status"] not in ("succeeded", "failed", "cancelled"):
            time.sleep(0.2)
            _, job = http_json("GET", f"{api}/jobs/{job['job_id']}")
        assert job["status"] == "succeeded", job
        return ds

    # 1. Empty state: nothing fabricated before a dataset is selected.
    await cdp.navigate(f"{base}/dashboard")
    await cdp.wait_for("typeof OlapApp !== 'undefined' && document.querySelector('#status-text').textContent !== 'Initializing…'", "init")
    await ui_click(cdp, "#tab-olap")
    await asyncio.sleep(0.3)
    empty_text = await cdp.js(f"{TEXT}('#olap-empty-state [data-role=\"title\"]')")
    checks.ok("empty state before any dataset", await cdp.js(f"{VIS}('#olap-empty-state')") and empty_text == "Upload a CSV to build the cube.", empty_text)
    stats = await cdp.js("OlapApp.debugSnapshot().renderer")
    checks.ok("no cube cells without a dataset", stats["counts"]["solid"] == 0 and stats["counts"]["edges"] == 0
              and not await cdp.js(f"{VIS}('#olap-workspace')"))

    ds_a = load(alpha_rows(), "alpha.csv")
    ds_b = load(beta_rows(), "beta.csv")
    await cdp.reload()
    await cdp.wait_for("typeof OlapApp !== 'undefined' && document.querySelector('#status-text').textContent !== 'Initializing…'", "init 2")
    await ui_click(cdp, "#tab-olap")
    await select_value(cdp, "#dataset-select", ds_a)
    await settle(cdp)

    # 2. The cube shows the selected dataset, consistent with the API.
    status, meta = http_json("GET", f"{api}/olap/meta?dataset_id={ds_a}")
    _, q = http_json("POST", f"{api}/olap/query", json.dumps({"state": meta["initial_state"]}).encode())
    want = await cdp.js(f"OlapCore.formatMoney({json.dumps(q['result']['totals']['revenue'])})")
    shown = await cdp.js(f"{TEXT}('#olap-kpis .olap-kpi:nth-child(2) .kpi-value')")
    checks.ok("revenue KPI equals the API grand total", shown == want, f"{shown} vs {want}")
    badge = await cdp.js(f"{TEXT}('#olap-integrity-badge')")
    checks.ok("integrity badge only claims what passed", badge.startswith("All ") and "passed" in badge and q["result"]["integrity"]["passed"], badge)
    rows = await cdp.js("document.querySelectorAll('#olap-table tbody tr').length")
    checks.ok("2D table rows = members + total row", rows == len(q["result"]["table"]["rows"]) + 1, f"{rows} rows")
    stats = await cdp.js("OlapApp.debugSnapshot().renderer")
    observed = sum(1 for c in q["result"]["cells"] if c["observed"])
    checks.ok("one instanced cube per observed cell, constant draw calls", stats["counts"]["solid"] == observed and stats["drawCalls"] <= 8,
              f"{stats['counts']} draw calls {stats['drawCalls']}")
    checks.ok("axis and member labels rendered", stats["labels"] >= sum(len(a["members"]) for a in q["result"]["axes"].values()), f"{stats['labels']} labels")
    baseline_geoms = stats["geometries"]
    gl = await cdp.js("""(() => { const g = OlapApp.renderer().renderer.getContext(); const ext = g.getExtension('WEBGL_debug_renderer_info');
        return ext ? g.getParameter(ext.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER); })()""")
    print(f"  WebGL renderer: {gl}")
    initial_state = await cdp.js("OlapApp.getState().state")
    initial_positions = await cdp.js(POSITIONS_JS)

    # 3. Hover tooltip, click-to-focus, empty click and Esc.
    pt = await lit_point(cdp)
    await mouse(cdp, "mouseMoved", pt["x"], pt["y"])
    await cdp.wait_for(f"{VIS}('#olap-tooltip')", "tooltip", 10)
    hovered = await cdp.js("OlapApp.renderer().hovered && OlapApp.renderer().hovered.id")
    cell = next(c for c in q["result"]["cells"] if c["id"] == hovered)
    tip = await cdp.js(f"{TEXT}('#olap-tooltip')")
    money = await cdp.js(f"OlapCore.formatMoney({json.dumps(cell['revenue'])})")
    checks.ok("tooltip shows the hovered cell's real values", money in tip and str(cell["lines"]) in tip, tip[:120])
    await mouse(cdp, "mousePressed", pt["x"], pt["y"])
    await mouse(cdp, "mouseReleased", pt["x"], pt["y"])
    await cdp.wait_for("(OlapApp.getState().state.focus || {}).kind === 'cell'", "cell focus", 15)
    await settle(cdp)
    lit = await cdp.js("window.__olapScene.instances.filter(i => i.role === 'LIT').length")
    checks.ok("clicking a cell focuses exactly that cell", lit == 1, f"{lit} lit")
    ctx_hit = await cdp.js("""(() => { const r = OlapApp.renderer(); const s = window.__olapScene;
       const c = s.instances.find(i => i.role === 'CONTEXT'); if (!c) return 'none';
       return OlapCore.pick({instances: [c]}, [c.position[0], c.position[1], 99], [0, 0, -1]) === null; })()""")
    checks.ok("context cells are not interactive", ctx_hit is True, str(ctx_hit))
    await cdp.js("document.querySelector('#olap-viewport').focus()")
    await cdp.send("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    await cdp.send("Input.dispatchKeyEvent", type="keyUp", key="Escape", code="Escape", windowsVirtualKeyCode=27)
    await cdp.wait_for("OlapApp.getState().state.focus === null", "Esc clears focus", 15)
    await settle(cdp)
    checks.ok("Esc clears the focus", True)
    await mouse(cdp, "mousePressed", pt["x"], pt["y"])
    await mouse(cdp, "mouseReleased", pt["x"], pt["y"])
    await cdp.wait_for("(OlapApp.getState().state.focus || {}).kind === 'cell'", "cell focus 2", 15)
    await settle(cdp)
    corner = await cdp.js("(() => { const r = OlapApp.renderer().renderer.domElement.getBoundingClientRect(); return {x: r.left + 8, y: r.top + 8}; })()")
    await mouse(cdp, "mousePressed", corner["x"], corner["y"])
    await mouse(cdp, "mouseReleased", corner["x"], corner["y"])
    await cdp.wait_for("OlapApp.getState().state.focus === null", "empty click clears focus", 15)
    await settle(cdp)
    checks.ok("clicking empty space clears the focus", True)

    # 4. The six operations through the real controls.
    await ui_click(cdp, '#olap-op-buttons [data-op="rollup"]')
    await select_value(cdp, "#olap-rollup-axis", "time")
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("OlapApp.getState().state.levels.time === 'all'", "roll-up", 20)
    await settle(cdp)
    rec = await cdp.js(f"{TEXT}('#olap-operation')")
    checks.ok("roll-up re-aggregates in SQL and reconciles", "Parents = sum of children" in rec, rec[:100])

    await ui_click(cdp, '#olap-op-buttons [data-op="drilldown"]')
    await select_value(cdp, "#olap-drill-axis", "time")
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("OlapApp.getState().state.levels.time === 'year'", "drill-down", 20)
    await settle(cdp)
    back = await cdp.js("OlapApp.getState().state")
    checks.ok("roll-up then drill-down restores the state", back == initial_state)
    await cdp.js("(() => { const s = document.querySelector('#olap-drill-member'); s.value = s.options[1].value; })()")
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("OlapApp.getState().state.expanded.time.length === 1", "member drill", 20)
    await settle(cdp)
    focus = await cdp.js("OlapApp.getState().state.focus")
    crumbs = await cdp.js(f"{TEXT}('#olap-breadcrumb')")
    checks.ok("member drill-down focuses the children and shows a breadcrumb with Up", focus["kind"] == "drill" and "Drill:" in crumbs and "Up" in crumbs, crumbs[:120])
    await cdp.js("Array.from(document.querySelectorAll('#olap-breadcrumb button')).find(b => b.textContent === 'Up').click()")
    await cdp.wait_for("OlapApp.getState().state.expanded.time.length === 0", "Up", 20)
    await settle(cdp)
    checks.ok("Up restores the hierarchy", await cdp.js("OlapApp.getState().state") == initial_state)

    await ui_click(cdp, '#olap-op-buttons [data-op="slice"]')
    await select_value(cdp, "#olap-slice-axis", "geo")
    france = await cdp.js("Array.from(document.querySelector('#olap-slice-member').options).find(o => o.textContent === 'France').value")
    await select_value(cdp, "#olap-slice-member", france)
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("(OlapApp.getState().state.selection || {}).kind === 'slice'", "slice", 20)
    await settle(cdp)
    sel = await cdp.js("OlapApp.getState().result.selection")
    kpi = await cdp.js(f"{TEXT}('#olap-kpis .olap-kpi:nth-child(2) .kpi-value')")
    checks.ok("slice KPI is the filtered SQL total", kpi == await cdp.js(f"OlapCore.formatMoney({json.dumps(sel['totals']['revenue'])})"), kpi)
    caption = await cdp.js(f"{TEXT}('#olap-table-caption')")
    frames = await cdp.js("OlapApp.debugSnapshot().renderer.frames")
    checks.ok("slice shows the plane, its frame and a 2D table", caption.startswith("Slice plane") and frames == 2, f"{caption[:60]} / {frames} frames")
    await cdp.js("document.querySelector('#olap-breadcrumb .olap-crumb-selection button').click()")
    await cdp.wait_for("OlapApp.getState().state.selection === null", "clear slice", 20)
    await settle(cdp)
    checks.ok("clearing the slice restores the state and exact positions",
              await cdp.js("OlapApp.getState().state") == initial_state and await cdp.js(POSITIONS_JS) == initial_positions)

    await ui_click(cdp, '#olap-op-buttons [data-op="dice"]')
    await cdp.js("""(() => { for (const legend of ['Geography', 'Product']) {
        const fs = Array.from(document.querySelectorAll('.olap-dice-group')).find(f => f.querySelector('legend').textContent === legend);
        const boxes = fs.querySelectorAll('input[type=checkbox]'); [0, 2].forEach(i => { if (boxes[i]) boxes[i].click(); }); } })()""")
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("(OlapApp.getState().state.selection || {}).kind === 'dice'", "dice", 20)
    await settle(cdp)
    dice_frames = await cdp.js("OlapApp.debugSnapshot().renderer.frames")
    caption = await cdp.js(f"{TEXT}('#olap-table-caption')")
    checks.ok("dice draws one boundary per contiguous block and a result table", dice_frames >= 2 and caption.startswith("Dice result"),
              f"{dice_frames} frames · {caption[:50]}")
    await ui_click(cdp, "#olap-op-panel .btn-secondary")
    await cdp.wait_for("OlapApp.getState().state.selection === null", "clear dice", 20)
    await settle(cdp)

    await ui_click(cdp, '#olap-op-buttons [data-op="pivot"]')
    await ui_click(cdp, "#olap-op-panel .btn-secondary")
    await cdp.wait_for("OlapApp.getState().state.axis_order[0] === 'geo'", "pivot", 20)
    await settle(cdp)
    pivot_caption = await cdp.js(f"{TEXT}('#olap-table-caption')")
    checks.ok("pivot swaps the axes of the 2D table", pivot_caption.startswith("Pivot table: Geography (rows) × Time"), pivot_caption[:70])
    await ui_click(cdp, "#olap-op-panel .btn-secondary")
    await cdp.wait_for("OlapApp.getState().state.axis_order[0] === 'time'", "pivot back", 20)
    await settle(cdp)
    checks.ok("pivoting twice restores the axis order and the exact cell positions",
              await cdp.js("OlapApp.getState().state") == initial_state and await cdp.js(POSITIONS_JS) == initial_positions)

    await ui_click(cdp, '#olap-op-buttons [data-op="cube"]')
    await ui_click(cdp, "#olap-op-panel .btn-primary")
    await cdp.wait_for("OlapApp.getState().state.show_totals === true", "cube", 20)
    await settle(cdp)
    totals = await cdp.js("window.__olapScene.instances.filter(i => i.role === 'TOTAL').length")
    checks.ok("CUBE draws subtotal and grand-total slabs", totals > 0 and (await cdp.js(f"{TEXT}('#olap-integrity-badge')")).startswith("All"), f"{totals} totals")
    await ui_click(cdp, "#olap-undo")
    await cdp.wait_for("OlapApp.getState().state.show_totals === false", "undo", 20)
    await ui_click(cdp, "#olap-redo")
    await cdp.wait_for("OlapApp.getState().state.show_totals === true", "redo", 20)
    await settle(cdp)
    checks.ok("undo and redo", True)

    # 5. Dataset switching.
    await select_value(cdp, "#dataset-select", ds_b)
    await cdp.wait_for(f"OlapApp.getState().datasetId === {json.dumps(ds_b)} && OlapApp.getState().status === 'ready'", "switch", 30)
    await settle(cdp)
    _, mb = http_json("GET", f"{api}/olap/meta?dataset_id={ds_b}")
    _, qb = http_json("POST", f"{api}/olap/query", json.dumps({"state": mb["initial_state"]}).encode())
    kpi_b = await cdp.js(f"{TEXT}('#olap-kpis .olap-kpi:nth-child(2) .kpi-value')")
    table_text = await cdp.js(f"{TEXT}('#olap-table')")
    checks.ok("switching datasets shows only the new dataset", kpi_b == await cdp.js(f"OlapCore.formatMoney({json.dumps(qb['result']['totals']['revenue'])})")
              and "France" not in table_text and "Spain" in table_text, kpi_b)
    await select_value(cdp, "#dataset-select", ds_a)
    await cdp.wait_for(f"OlapApp.getState().datasetId === {json.dumps(ds_a)} && OlapApp.getState().status === 'ready'", "switch back", 30)
    await settle(cdp)

    # 6. Stress: randomised operations, some dispatched mid-animation, then reset.
    await cdp.js(f"window.__randomOp = {RANDOM_OP_JS}")
    await cdp.js("OlapApp.renderer().resetFrameStats()")
    errors_before = len(cdp.console_errors)
    t0 = time.time()
    for i in range(steps):
        op = await cdp.js(f"window.__randomOp({1000 + i * 7919})")
        res = await cdp.js(f"OlapApp.dispatch({json.dumps(op)}).then(r => r ? 'ok' : (OlapApp.getState().error || {{}}).message || 'aborted')")
        if res != "ok":
            checks.ok(f"stress step {i} {op['op']}", False, str(res)[:200])
        if i % 3 != 0:  # two thirds of the steps wait for the animation; the rest interrupt it
            await settle(cdp)
        else:
            await asyncio.sleep(0.12)
    await settle(cdp)
    stress_stats = await cdp.js("OlapApp.debugSnapshot().renderer")
    fm, wm = stress_stats["frameMs"], stress_stats["workMs"]
    checks.ok(f"{steps} randomised operations without errors", len(cdp.console_errors) == errors_before and not cdp.exceptions,
              f"{time.time() - t0:.1f}s; animated frames: interval p50 {fm['p50']} / p95 {fm['p95']} / max {fm['max']} ms, "
              f"CPU work p50 {wm['p50']} / p95 {wm['p95']} / max {wm['max']} ms over {wm['samples']} frames")
    await ui_click(cdp, "#olap-reset")
    await cdp.wait_for("OlapApp.getState().state.show_totals === false && OlapApp.getState().state.selection === null", "reset", 30)
    await settle(cdp)
    # reset returns to the data-driven initial state; with the camera untouched the positions are identical
    end_positions = await cdp.js(POSITIONS_JS)
    same_state = await cdp.js("OlapApp.getState().state") == initial_state
    drift = [k for k in initial_positions if end_positions.get(k) != initial_positions[k]]
    checks.ok("after the stress run, reset restores the exact initial positions (no drift)", same_state and not drift and
              set(end_positions) == set(initial_positions), f"{len(drift)} drifted")
    end_stats = await cdp.js("OlapApp.debugSnapshot().renderer")
    checks.ok("GPU resources do not grow", end_stats["geometries"] <= baseline_geoms + 1 and end_stats["textures"] == 0,
              f"geometries {baseline_geoms} -> {end_stats['geometries']}, textures {end_stats['textures']}, programs {end_stats['programs']}")

    # 7. Rendering pauses while the tab is hidden.
    await ui_click(cdp, "#tab-eda")
    await asyncio.sleep(0.6)
    paused = not await cdp.js("OlapApp.debugSnapshot().renderer.running")
    await ui_click(cdp, "#tab-olap")
    await asyncio.sleep(0.3)
    checks.ok("render loop stops when the cube tab is hidden", paused)

    # 8. Full screen. Headless Chrome has no user activation here, so this usually exercises the overlay fallback.
    before_w = await cdp.js("OlapApp.renderer().renderer.domElement.clientWidth")
    await ui_click(cdp, "#olap-fullscreen")
    await asyncio.sleep(0.5)
    fs = await cdp.js("(() => ({w: OlapApp.renderer().renderer.domElement.clientWidth, iw: innerWidth,"
                      " pressed: document.querySelector('#olap-fullscreen').getAttribute('aria-pressed')}))()")
    checks.ok("full screen fills the window and resizes the canvas", abs(fs["w"] - fs["iw"]) <= 20 and fs["pressed"] == "true", str(fs))
    await ui_click(cdp, "#olap-fullscreen")
    await asyncio.sleep(0.5)
    after_w = await cdp.js("OlapApp.renderer().renderer.domElement.clientWidth")
    pressed = await cdp.js("document.querySelector('#olap-fullscreen').getAttribute('aria-pressed')")
    checks.ok("leaving full screen restores the canvas", abs(after_w - before_w) <= 1 and pressed == "false", f"{before_w} -> {after_w}")

    # 9. Deep link: /dashboard#olap opens the cube tab and the renderer is live.
    await cdp.navigate("about:blank")
    await cdp.navigate(f"{base}/dashboard#olap")
    await cdp.wait_for("typeof OlapApp !== 'undefined' && OlapApp.debugSnapshot().store && OlapApp.debugSnapshot().store.status === 'ready'", "deep-linked cube", 60)
    await settle(cdp)
    deep = await cdp.js("({tab: document.querySelector('#tab-olap').getAttribute('aria-selected'), visible: OlapApp.renderer().visible,"
                        " solid: OlapApp.debugSnapshot().renderer.counts.solid})")
    checks.ok("deep link #olap opens a live cube", deep["tab"] == "true" and deep["visible"] is True and deep["solid"] > 0, str(deep))
    checks.ok("no uncaught JavaScript exceptions", not cdp.exceptions, "; ".join(cdp.exceptions)[:500])
    checks.ok("no console errors", not cdp.console_errors, "; ".join(cdp.console_errors)[:500])


async def run(args) -> int:
    browser = find_browser(args.browser)
    root = Path(tempfile.mkdtemp(prefix="sri_cube_"))
    env = dict(os.environ)
    env.update({
        "DATASETS_DIR": str(root / "datasets"), "REGISTRY_DB_PATH": str(root / "registry.sqlite3"),
        "DATA_RAW_DIR": str(root / "raw"), "DATA_PROCESSED_DIR": str(root / "processed"),
        "OUTPUTS_DIR": str(root / "outputs"), "PROFILING_DIR": str(root / "outputs" / "profiling"),
        "PREPROCESSING_DIR": str(root / "outputs" / "preprocessing"), "ENABLE_CLOUD_EXPORT": "false",
        "SUPABASE_URL": "", "SUPABASE_KEY": "", "SUPABASE_SERVICE_ROLE_KEY": "",
    })
    port, dport = free_port(), free_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "src.app.main:app", "--host", "127.0.0.1",
                               "--port", str(port), "--log-level", "warning"], cwd=REPO, env=env)
    chrome = None
    checks = Checks()
    try:
        for _ in range(200):
            try:
                if http_json("GET", f"{base}/api/health")[0] == 200:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        chrome = subprocess.Popen([browser, "--headless=new", f"--remote-debugging-port={dport}",
                                   f"--user-data-dir={root / 'browser-profile'}", "--no-first-run",
                                   "--no-default-browser-check", "--disable-extensions", "--window-size=1440,1200",
                                   "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        targets = None
        for _ in range(200):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{dport}/json/list", timeout=2) as res:
                    targets = [t for t in json.loads(res.read()) if t.get("type") == "page"]
                if targets:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        print(f"browser: {browser}\napi: {base}\n")
        async with websockets.connect(targets[0]["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
            cdp = CDP(ws)
            await cdp.start()
            try:
                await scenario(cdp, base, checks, args.steps)
            except AssertionError as err:
                checks.ok("scenario completed", False, str(err))
            finally:
                for e in cdp.exceptions[:10]:
                    print("  exception:", e[:400])
                for e in cdp.console_errors[:10]:
                    print("  console:", e[:300])
                if cdp.reader:
                    cdp.reader.cancel()
    finally:
        if chrome:
            chrome.terminate()
            try:
                chrome.wait(10)
            except subprocess.TimeoutExpired:
                chrome.kill()
        server.terminate()
        try:
            server.wait(15)
        except subprocess.TimeoutExpired:
            server.kill()
        if not args.keep:
            time.sleep(0.5)
            shutil.rmtree(root, onerror=_force_remove)
    failed = [r for r in checks.results if not r[1]]
    print(f"\n{len(checks.results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--browser", help="Path to chrome/msedge executable")
    parser.add_argument("--steps", type=int, default=60, help="Randomised operations in the stress run")
    parser.add_argument("--keep", action="store_true", help="Keep the temporary data directory")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
