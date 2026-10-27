"""
Frontend checks that run without a browser:

* the Node unit tests of the cube core and store (tests/js/*.test.cjs);
* a cross-language contract check: real API responses (including member keys with
  reserved characters and the Unknown country) are fed through the browser core,
  which must classify roles, member IDs and labels consistently with the server.

Skipped when Node.js is not installed. Browser rendering is covered by tests/ui_cube.py.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.app.main import app
from tests.olap_fixtures import Row, to_csv
from tests.test_olap_engine import find, initial, members, operate, query, ref

client = TestClient(app)
JS = Path(__file__).resolve().parent / "js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def test_node_unit_tests():
    files = sorted(str(p) for p in JS.glob("*.test.cjs"))
    proc = subprocess.run([NODE, "--test", *files], capture_output=True, text=True, timeout=300)
    # Exit code is the reporter-independent signal (Node >= 20 defaults to the spec reporter, not TAP).
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]


@pytest.fixture(scope="module")
def tricky_dataset():
    from tests.conftest import upload_and_ingest
    codes = ["A|B", "C=D", "100%", "~X", "0007", "plain"]
    countries = ["Côte d'Ivoire", "=Equals", "~tilde", None, "Unknown"]
    rows = []
    for i in range(60):
        ts = datetime(2015, 1 + i % 6, 1 + i % 27, 10, 0)
        rows.append(Row(str(990000 + i), codes[i % len(codes)], f"ITEM {i % 6}", 1 + i % 4, ts, "1.50",
                        str(40000 + i % 5), countries[i % len(countries)]))
    ds, job, _ = upload_and_ingest(client, to_csv(rows), "tricky_keys.csv")
    assert job["status"] == "succeeded"
    return ds


def test_browser_core_consumes_real_responses(olap_alpha, tricky_dataset, tmp_path):
    cases = []
    for ds in (olap_alpha[0], tricky_dataset):
        s0 = initial(ds, top_n={"product": 25, "geo": 25})
        r0 = query(s0)
        cases.append({"name": f"{ds}:initial", "state": s0, "result": r0})
        for m in members(r0, "geo") + members(r0, "product"):
            axis = "geo" if m["level"] == "country" else "product"
            sl = operate(s0, {"op": "slice", "axis": axis, "member": ref(m)})
            cases.append({"name": f"{ds}:slice:{m['id']}", "state": sl["state"], "result": sl["result"]})
        geo = members(r0, "geo")[:3]
        prod = members(r0, "product")[:3]
        d = operate(s0, {"op": "dice", "geo": [ref(m) for m in geo], "product": [ref(m) for m in prod]})
        cases.append({"name": f"{ds}:dice", "state": d["state"], "result": d["result"]})
        hidden = operate(d["state"], {"op": "set_view", "hide_context": True})
        cases.append({"name": f"{ds}:dice-hidden", "state": hidden["state"], "result": hidden["result"] or d["result"]})
        tm = next(m for m in members(r0, "time") if m["can_drill"])
        dr = operate(s0, {"op": "drilldown", "axis": "time", "member": ref(tm)})
        cases.append({"name": f"{ds}:drill", "state": dr["state"], "result": dr["result"]})
        cube = operate(s0, {"op": "cube", "show_totals": True})
        cases.append({"name": f"{ds}:cube", "state": cube["state"], "result": cube["result"]})
        total = next(c for c in cube["result"]["cells"] if c["kind"] == "subtotal" and c["observed"])
        fc = operate(cube["state"], {"op": "focus_cell", "cell": total["coords"]})
        cases.append({"name": f"{ds}:focus-total", "state": fc["state"], "result": fc["result"] or cube["result"]})
        pv = operate(cube["state"], {"op": "pivot", "rotate": "forward"})
        cases.append({"name": f"{ds}:pivot", "state": pv["state"], "result": pv["result"]})
    weird = members(query(initial(tricky_dataset, top_n={"product": 25})), "product")
    assert {m["key"] for m in weird} >= {"A|B", "C=D", "100%", "~X", "0007"}
    assert find(query(initial(tricky_dataset)), "geo", None)["id"] == "country=~null"
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = subprocess.run([NODE, str(JS / "contract_check.cjs"), str(path)], capture_output=True, text=True, timeout=300)
    out = json.loads(proc.stdout.strip().splitlines()[-1]) if proc.stdout.strip() else {"failures": [proc.stderr]}
    assert proc.returncode == 0 and not out["failures"], out["failures"][:10]
    assert len(out["summary"]) == len(cases) > 20
