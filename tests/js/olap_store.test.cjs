'use strict';
// Store tests: stale responses, history, dataset switching, errors (node --test tests/js)
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { createStore } = require(path.join(__dirname, '..', '..', 'src', 'app', 'static', 'olap', 'olap-store.js'));

/** A fake API whose responses are resolved by the test, in any order; aborts reject like fetch. */
function fakeApi() {
  const calls = [];
  const fetchJson = (url, opts) => new Promise((resolve, reject) => {
    const call = { url, body: opts.body ? JSON.parse(opts.body) : null, resolve, reject, aborted: false };
    if (opts.signal) {
      opts.signal.addEventListener('abort', () => {
        call.aborted = true;
        const err = new Error('aborted');
        err.name = 'AbortError';
        reject(err);
      });
    }
    calls.push(call);
  });
  return { calls, fetchJson };
}

const tick = () => new Promise(r => setImmediate(r));
const st = (tag) => ({ dataset_id: 'ds_0123456789ab', tag });
const result = (key) => ({ query_key: key, totals: { revenue: '1' }, cells: [] });

async function loaded() {
  const api = fakeApi();
  const store = createStore({ fetchJson: api.fetchJson });
  const p = store.setDataset('ds_0123456789ab');
  await tick();
  api.calls[0].resolve({ initial_state: st('s0'), limits: {}, capabilities: {} });
  await tick();
  api.calls[1].resolve({ state: st('s0'), result_key: 'k0', result: result('k0') });
  await p;
  return { api, store };
}

test('initial load: meta then query of the data-driven initial state', async () => {
  const { api, store } = await loaded();
  assert.match(api.calls[0].url, /\/olap\/meta\?dataset_id=ds_0123456789ab$/);
  assert.deepEqual(api.calls[1].body, { state: st('s0') });
  const s = store.getState();
  assert.equal(s.status, 'ready');
  assert.deepEqual(s.state, st('s0'));
  assert.equal(s.resultKey, 'k0');
});

test('a stale response can never overwrite a newer state', async () => {
  const { api, store } = await loaded();
  const first = store.dispatch({ op: 'rollup', axis: 'time' });
  await tick();
  const second = store.dispatch({ op: 'pivot', rotate: 'forward' });
  await tick();
  const [slow, fast] = [api.calls[2], api.calls[3]];
  assert.ok(slow.aborted, 'the superseded request is aborted');
  fast.resolve({ state: st('s2'), result_key: 'k2', result: result('k2'), operation: { op: 'pivot' } });
  await second;
  slow.resolve({ state: st('s1'), result_key: 'k1', result: result('k1'), operation: { op: 'rollup' } }); // too late
  await first;
  await tick();
  const s = store.getState();
  assert.deepEqual(s.state, st('s2'));
  assert.equal(s.resultKey, 'k2');
  assert.equal(s.past.length, 1);
  // operations always start from the committed state
  assert.deepEqual(fast.body.state, st('s0'));
});

test('late responses for a previous dataset are dropped on switch', async () => {
  const { api, store } = await loaded();
  const pending = store.dispatch({ op: 'rollup', axis: 'time' });
  await tick();
  const sw = store.setDataset(null);
  api.calls[2].resolve({ state: st('old'), result_key: 'kx', result: result('kx'), operation: {} });
  await pending;
  await sw;
  const s = store.getState();
  assert.equal(s.status, 'empty');
  assert.equal(s.state, null);
  assert.equal(s.result, null);
});

test('undo and redo travel through committed states', async () => {
  const { api, store } = await loaded();
  const op1 = store.dispatch({ op: 'rollup', axis: 'time' });
  await tick();
  api.calls[2].resolve({ state: st('s1'), result_key: 'k1', result: result('k1'), operation: { op: 'rollup' } });
  await op1;
  const undo = store.undo();
  await tick();
  assert.deepEqual(api.calls[3].body, { state: st('s0') });
  api.calls[3].resolve({ state: st('s0'), result_key: 'k0', result: result('k0') });
  await undo;
  let s = store.getState();
  assert.deepEqual(s.state, st('s0'));
  assert.ok(s.canRedo && !s.canUndo);
  const redo = store.redo();
  await tick();
  api.calls[4].resolve({ state: st('s1'), result_key: 'k1', result: result('k1') });
  await redo;
  s = store.getState();
  assert.deepEqual(s.state, st('s1'));
  assert.ok(s.canUndo && !s.canRedo);
});

test('an omitted (unchanged) result keeps the current result object', async () => {
  const { api, store } = await loaded();
  const before = store.getState().result;
  const p = store.dispatch({ op: 'clear_focus' });
  await tick();
  assert.equal(api.calls[2].body.known_result_key, 'k0');
  api.calls[2].resolve({ state: st('s0-focus'), result_key: 'k0', result: null, operation: { op: 'clear_focus' } });
  await p;
  assert.equal(store.getState().result, before);
});

test('a failed operation keeps the previous state and reports the error', async () => {
  const { api, store } = await loaded();
  const p = store.dispatch({ op: 'drilldown', axis: 'product' });
  await tick();
  const err = new Error('Product is the finest Product level.');
  err.code = 'invalid_operation';
  err.status = 422;
  api.calls[2].reject(err);
  await p;
  const s = store.getState();
  assert.deepEqual(s.state, st('s0'));
  assert.equal(s.status, 'ready');
  assert.equal(s.error.code, 'invalid_operation');
  assert.equal(s.past.length, 0);
});
