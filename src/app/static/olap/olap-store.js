/**
 * OLAP store: the client's single source of truth for the cube.
 *
 * Holds the canonical state returned by the server, the matching query result, the
 * undo/redo history and the request lifecycle. Every operation goes through
 * dispatch() -> POST /api/olap/operate; the server applies the pure transition and
 * evaluates SQL. The store never edits cell values or computes totals.
 *
 * Stale responses cannot win: each request carries a sequence number and an
 * AbortController; starting a new request aborts the previous one, and a response
 * whose sequence (or dataset generation) is not the latest is dropped.
 *
 * Works in the browser (window.OlapStore) and in Node tests (require()).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.OlapStore = factory();
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const HISTORY_LIMIT = 100;

  function sameState(a, b) {
    return JSON.stringify(a) === JSON.stringify(b);
  }

  function createStore(options) {
    const fetchJson = options.fetchJson;
    const api = options.api || '/api';
    const listeners = new Set();
    let generation = 0;
    let seq = 0;
    let inflight = null;

    const s = {
      datasetId: null,
      meta: null,
      state: null,
      result: null,
      resultKey: null,
      past: [],
      future: [],
      lastOperation: null,
      status: 'empty',      // empty | loading | ready | error
      error: null,
      pending: null,        // description of the request in flight
    };

    function snapshot() {
      return { ...s, canUndo: s.past.length > 0, canRedo: s.future.length > 0 };
    }

    function emit(change) {
      const snap = snapshot();
      listeners.forEach(fn => {
        try { fn(snap, change || {}); } catch (err) { if (options.onListenerError) options.onListenerError(err); }
      });
    }

    function begin(label) {
      if (inflight) inflight.controller.abort();
      const controller = typeof AbortController !== 'undefined' ? new AbortController() : { abort() {}, signal: undefined };
      const ticket = { seq: ++seq, generation, controller };
      inflight = ticket;
      s.pending = label;
      return ticket;
    }

    function current(ticket) {
      return ticket.seq === seq && ticket.generation === generation;
    }

    function finish(ticket) {
      if (inflight === ticket) inflight = null;
      if (current(ticket)) s.pending = null;
    }

    function isAbort(err) {
      return err && (err.name === 'AbortError' || err.code === 'aborted');
    }

    async function request(ticket, path, body) {
      const opts = body === undefined ? { method: 'GET', signal: ticket.controller.signal }
        : { method: 'POST', body: JSON.stringify(body), signal: ticket.controller.signal };
      return fetchJson(api + path, opts);
    }

    function fail(ticket, err, change) {
      if (!current(ticket) || isAbort(err)) return;
      s.error = { message: err.message || String(err), code: err.code || null, status: err.status || null };
      s.status = s.result ? 'ready' : 'error';
      emit({ type: 'error', ...change });
    }

    async function setDataset(datasetId) {
      generation += 1;
      if (inflight) { inflight.controller.abort(); inflight = null; }
      const prevResult = s.result;
      Object.assign(s, { datasetId: datasetId || null, meta: null, state: null, result: null, resultKey: null,
        past: [], future: [], lastOperation: null, error: null, pending: null,
        status: datasetId ? 'loading' : 'empty' });
      emit({ type: 'dataset', prevResult });
      if (!datasetId) return;
      const ticket = begin('Loading the cube');
      try {
        const meta = await request(ticket, `/olap/meta?dataset_id=${encodeURIComponent(datasetId)}`);
        if (!current(ticket)) return;
        s.meta = meta;
        const res = await request(ticket, '/olap/query', { state: meta.initial_state });
        if (!current(ticket)) return;
        Object.assign(s, { state: res.state, result: res.result, resultKey: res.result_key, status: 'ready', error: null });
        finish(ticket);
        emit({ type: 'result', reason: 'load', prevResult: null });
      } catch (err) {
        finish(ticket);
        fail(ticket, err, { reason: 'load' });
      }
    }

    async function dispatch(operation) {
      if (!s.state) return null;
      const ticket = begin(operation.op);
      const before = { state: s.state, result: s.result };
      emit({ type: 'pending', operation });
      try {
        const res = await request(ticket, '/olap/operate',
          { state: s.state, operation, known_result_key: s.resultKey });
        if (!current(ticket)) return null;
        finish(ticket);
        let result = res.result;
        if (!result) {
          if (res.result_key !== s.resultKey) throw new Error('The server omitted a changed result.');
          result = s.result;
        }
        if (!sameState(res.state, s.state)) {
          s.past.push(s.state);
          if (s.past.length > HISTORY_LIMIT) s.past.shift();
          s.future = [];
        }
        Object.assign(s, { state: res.state, result, resultKey: res.result_key, lastOperation: res.operation,
          status: 'ready', error: null });
        emit({ type: 'result', reason: 'operation', operation, prevState: before.state, prevResult: before.result });
        return res;
      } catch (err) {
        finish(ticket);
        fail(ticket, err, { reason: 'operation', operation });
        return null;
      }
    }

    async function travel(direction) {
      const from = direction === 'undo' ? s.past : s.future;
      const to = direction === 'undo' ? s.future : s.past;
      if (!from.length || !s.state) return;
      const target = from[from.length - 1];
      const ticket = begin(direction);
      const before = { state: s.state, result: s.result };
      try {
        const res = await request(ticket, '/olap/query', { state: target });
        if (!current(ticket)) return;
        finish(ticket);
        from.pop();
        to.push(s.state);
        Object.assign(s, { state: res.state, result: res.result, resultKey: res.result_key,
          lastOperation: { op: direction, summary: direction === 'undo' ? 'Undid the last step.' : 'Redid the step.',
            reconciliation: null, sql: [], before: before.result && before.result.totals, after: res.result.totals },
          status: 'ready', error: null });
        emit({ type: 'result', reason: direction, prevState: before.state, prevResult: before.result });
      } catch (err) {
        finish(ticket);
        fail(ticket, err, { reason: direction });
      }
    }

    return {
      getState: snapshot,
      subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
      setDataset,
      dispatch,
      undo: () => travel('undo'),
      redo: () => travel('redo'),
      async reload() {
        if (!s.state) return;
        const ticket = begin('reload');
        try {
          const res = await request(ticket, '/olap/query', { state: s.state });
          if (!current(ticket)) return;
          finish(ticket);
          Object.assign(s, { result: res.result, resultKey: res.result_key, status: 'ready', error: null });
          emit({ type: 'result', reason: 'reload', prevResult: s.result });
        } catch (err) {
          finish(ticket);
          fail(ticket, err, { reason: 'reload' });
        }
      },
      _debug: () => ({ seq, generation, inflight: Boolean(inflight) }),
    };
  }

  return { createStore, HISTORY_LIMIT };
}));
