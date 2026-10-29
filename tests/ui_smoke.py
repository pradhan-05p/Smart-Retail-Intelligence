"""
Headless-browser smoke test of the dashboard's dataset workflow (optional, manual).

Not collected by pytest (file name does not start with ``test_``) because it needs a
local Chrome or Edge. It starts the API on a free port with every writable path
redirected to a temporary directory, drives the real UI through the Chrome DevTools
Protocol and fails on any uncaught JavaScript exception.

Covered: empty state without a dataset, the drop handler with browser-side type and
size checks (synthetic drop events), file selection with the 50-row browser
preview, streamed upload, server inspection and mapping review, background load with
polling, results, switching to the dataset, the audit tab (raw / validated / cleaned /
warehouse), HTML escaping of file-provided values, selection surviving a reload,
switching between two datasets, upload cancellation (throttled network), deletion,
and (unless --skip-sample) loading the bundled 779k-row sample through the UI.

    python tests/ui_smoke.py [--browser PATH] [--skip-sample] [--keep]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    import websockets
except ImportError:  # pragma: no cover - optional tool
    sys.exit("This smoke test needs the 'websockets' package (installed with uvicorn[standard]).")

REPO = Path(__file__).resolve().parent.parent
XSS_DESCRIPTION = '<img src=x onerror="window.__xss=1">'
XSS_HEADER = 'Notes<script>window.__xss2=1</script>'
XSS_NAME = '<img src=x onerror=window.__xss3=1>'


# ── helpers ──────────────────────────────────────────────────────────────────

def _force_remove(func, path, _exc_info):
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_browser(explicit: str | None) -> str:
    candidates = [
        explicit, os.environ.get("SRI_BROWSER"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser"),
        shutil.which("microsoft-edge"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    sys.exit("No Chrome/Edge found. Pass --browser PATH or set SRI_BROWSER.")


def http_json(method: str, url: str, body: bytes | None = None, content_type: str = "application/json"):
    req = urllib.request.Request(url, data=body, method=method, headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=120) as res:
            return res.status, json.loads(res.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"null")


def retail_csv(country: str, invoices: int, price_factor: float, seed_offset: int = 0) -> str:
    """Small retail file with a quoted comma, a cancellation, a missing customer, an
    invalid date, a zero-prefixed SKU and HTML in a description and an extra header."""
    lines = [f"Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country,{XSS_HEADER}"]
    products = [("0042A", "ZERO-PREFIXED SKU"), ("85123A", "WHITE HANGING HEART, T-LIGHT HOLDER"),
                ("71053", "WHITE METAL LANTERN"), ("22423", XSS_DESCRIPTION)]
    for i in range(invoices):
        inv = f"{600000 + seed_offset + i}"
        day = 1 + i % 28
        month = 1 + (i // 28) % 12
        for j, (code, desc) in enumerate(products[: 2 + i % 3]):
            qty = 1 + (i + j) % 5
            price = round((1.25 + j) * price_factor, 2)
            cust = "" if i % 17 == 0 else str(13000 + i % 23)
            desc_field = '"' + desc.replace('"', '""') + '"'
            lines.append(f"{inv},{code},{desc_field},{qty},2011-{month:02d}-{day:02d} 10:{j:02d}:00,{price},{cust},{country},n{i}")
    lines.append(f"C{600000 + seed_offset},0042A,ZERO-PREFIXED SKU,-1,2011-02-01 09:00:00,1.25,13001,{country},cancel")
    lines.append(f"{700000 + seed_offset},0042A,ZERO-PREFIXED SKU,1,not-a-date,1.25,13001,{country},bad date")
    return "\n".join(lines) + "\n"


class CDP:
    """Minimal Chrome DevTools Protocol client for one page target."""

    def __init__(self, ws):
        self.ws = ws
        self.next_id = 0
        self.pending: dict[int, asyncio.Future] = {}
        self.exceptions: list[str] = []
        self.console_errors: list[str] = []
        self.dialogs: list[str] = []
        self.load_events = 0
        self.reader: asyncio.Task | None = None

    async def start(self):
        self.reader = asyncio.create_task(self._read())
        for domain in ("Page", "Runtime", "Log", "Network", "DOM"):
            await self.send(f"{domain}.enable")

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg:
                fut = self.pending.pop(msg["id"], None)
                if fut and not fut.done():
                    if "error" in msg:
                        fut.set_exception(RuntimeError(str(msg["error"])))
                    else:
                        fut.set_result(msg.get("result", {}))
                continue
            method, params = msg.get("method"), msg.get("params", {})
            if method == "Runtime.exceptionThrown":
                d = params.get("exceptionDetails", {})
                self.exceptions.append((d.get("exception") or {}).get("description") or d.get("text", "?"))
            elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
                self.console_errors.append(" ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", [])))
            elif method == "Log.entryAdded" and params.get("entry", {}).get("level") == "error":
                e = params["entry"]
                self.console_errors.append(f"{e.get('source')}: {e.get('text')} {e.get('url', '')}")
            elif method == "Page.javascriptDialogOpening":
                self.dialogs.append(params.get("message", ""))
                asyncio.create_task(self.send("Page.handleJavaScriptDialog", accept=True))
            elif method == "Page.loadEventFired":
                self.load_events += 1

    async def send(self, method: str, **params):
        self.next_id += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[self.next_id] = fut
        await self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        return await asyncio.wait_for(fut, 120)

    async def js(self, expression: str):
        res = await self.send("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in res:
            raise RuntimeError(f"evaluation failed: {res['exceptionDetails'].get('text')} :: {expression[:120]}")
        return res.get("result", {}).get("value")

    async def wait_for(self, expression: str, what: str, timeout: float = 30.0):
        deadline = time.time() + timeout
        last_err = None
        while time.time() < deadline:
            try:
                if await self.js(expression):
                    return
            except RuntimeError as err:
                last_err = err
            await asyncio.sleep(0.1)
        raise AssertionError(f"Timed out after {timeout:.0f}s waiting for {what}" + (f" ({last_err})" if last_err else ""))

    async def set_file(self, selector: str, path: Path):
        doc = await self.send("DOM.getDocument", depth=0)
        node = await self.send("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)
        await self.send("DOM.setFileInputFiles", files=[str(path)], nodeId=node["nodeId"])

    async def navigate(self, url: str):
        before = self.load_events
        await self.send("Page.navigate", url=url)
        deadline = time.time() + 30
        while self.load_events <= before and time.time() < deadline:
            await asyncio.sleep(0.05)

    async def reload(self):
        before = self.load_events
        await self.send("Page.reload", ignoreCache=True)
        deadline = time.time() + 30
        while self.load_events <= before and time.time() < deadline:
            await asyncio.sleep(0.05)


VIS = "((s) => { const e = document.querySelector(s); return !!e && e.checkVisibility(); })"
TEXT = "((s) => { const e = document.querySelector(s); return e ? e.textContent.trim() : null; })"


class Checks:
    def __init__(self):
        self.results: list[tuple[str, bool, str]] = []

    def ok(self, name: str, cond: bool, detail: str = ""):
        self.results.append((name, bool(cond), detail))
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


# ── the scenario ─────────────────────────────────────────────────────────────

async def scenario(cdp: CDP, base: str, work: Path, checks: Checks, run_sample: bool, datasets_dir: Path):
    api = f"{base}/api"

    async def ui_ready():
        await cdp.wait_for(f"{TEXT}('#status-text') && {TEXT}('#status-text') !== 'Initializing…'", "app init")

    async def upload_through_ui(path: Path, display_name: str | None = None):
        await cdp.js("document.querySelector('#btn-upload').click()")
        await cdp.wait_for(f"{VIS}('#ingest-modal')", "upload modal")
        await cdp.set_file("#ingest-file", path)
        try:
            await cdp.wait_for("!document.querySelector('#ingest-upload-btn').disabled", "file accepted", 3)
        except AssertionError:  # older browsers: setFileInputFiles may not fire 'change'
            await cdp.js("document.querySelector('#ingest-file').dispatchEvent(new Event('change', {bubbles: true}))")
            await cdp.wait_for("!document.querySelector('#ingest-upload-btn').disabled", "file accepted")
        await cdp.wait_for(f"{VIS}('#ingest-preview')", "browser preview")
        preview_rows = await cdp.js("document.querySelectorAll('#ingest-preview-table tbody tr').length")
        await cdp.js("document.querySelector('#ingest-upload-btn').click()")
        await cdp.wait_for(f"{VIS}('section.ingest-step[data-step=\"map\"]')", "mapping step", 60)
        if display_name is not None:
            await cdp.js(f"(() => {{ const i = document.querySelector('#ingest-name'); i.value = {json.dumps(display_name)}; "
                         "i.dispatchEvent(new Event('input', {bubbles: true})); })()")
        await cdp.js("document.querySelector('#ingest-start').click()")
        await cdp.wait_for(f"{VIS}('section.ingest-step[data-step=\"done\"]')", "load results", 300)
        return await cdp.js("ingest.datasetId"), preview_rows

    # 1. Empty state: nothing is loaded implicitly.
    await cdp.navigate(f"{base}/dashboard")
    await ui_ready()
    checks.ok("no-dataset banner shown on first visit", await cdp.js(f"{VIS}('#no-dataset-banner')"))
    checks.ok("KPIs empty without a dataset", await cdp.js(f"{TEXT}('#kpi-revenue')") == "—")
    status, listing = http_json("GET", f"{api}/datasets")
    checks.ok("registry empty at start", status == 200 and listing["total"] == 0)

    # 1b. Drag-and-drop handler and client-side type / size validation (synthetic drop events).
    await cdp.js("document.querySelector('#btn-upload').click()")
    await cdp.wait_for(f"{VIS}('#ingest-modal')", "upload modal (drop test)")
    drop = ("((name, text) => { const dt = new DataTransfer(); "
            "dt.items.add(new File([text], name, {type: 'text/csv'})); "
            "document.querySelector('#ingest-dropzone').dispatchEvent("
            "new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true})); })")
    small_csv = json.dumps("Invoice,StockCode,Quantity,InvoiceDate,Price\n1,A,1,2011-01-01 10:00:00,1.0\n")
    await cdp.js(f"{drop}('report.pdf', '%PDF-1.4')")
    checks.ok("dropped non-CSV file is refused in the browser",
              await cdp.js(f"{VIS}('#ingest-error') && document.querySelector('#ingest-upload-btn').disabled"),
              await cdp.js(f"{TEXT}('#ingest-error')"))
    limit = await cdp.js("state.config.limits.max_upload_bytes")
    await cdp.js("state.config.limits.max_upload_bytes = 10")
    await cdp.js(f"{drop}('big.csv', {small_csv})")
    too_big = await cdp.js(f"({TEXT}('#ingest-error') || '').includes('the limit is')")
    await cdp.js(f"state.config.limits.max_upload_bytes = {json.dumps(limit)}")
    checks.ok("dropped file over the size limit is refused in the browser", too_big)
    await cdp.js(f"{drop}('dropped.csv', {small_csv})")
    await cdp.wait_for(f"{VIS}('#ingest-preview')", "preview of the dropped file")
    checks.ok("dropped CSV is accepted and previewed",
              not await cdp.js("document.querySelector('#ingest-upload-btn').disabled")
              and await cdp.js("document.querySelectorAll('#ingest-preview-table tbody tr').length") == 1)
    await cdp.js("closeIngestModal()")
    await cdp.wait_for(f"!{VIS}('#ingest-modal')", "modal closed (drop test)")
    _, listing = http_json("GET", f"{api}/datasets")
    checks.ok("closing before upload stores nothing", listing["total"] == 0)

    # 2. Upload -> preview -> inspection -> mapping -> load -> results.
    first = work / "first_upload.csv"
    first.write_text(retail_csv("France", 80, 1.0), encoding="utf-8")
    ds1, preview_rows = await upload_through_ui(first, XSS_NAME)
    checks.ok("browser preview shows the first 50 rows", preview_rows == 50, f"{preview_rows} rows")
    status, audit1 = http_json("GET", f"{api}/datasets/{ds1}/audit")
    counts = audit1["manifest"]["counts"]
    checks.ok("load succeeded and recorded counts", status == 200 and counts["rows_loaded"] > 0,
              f"read {counts['records_read']}, rejected {counts['rows_rejected']}, loaded {counts['rows_loaded']}")
    result_text = await cdp.js(f"{TEXT}('#ingest-result')")
    checks.ok("results step shows the loaded row count",
              await cdp.js(f"num({counts['rows_loaded']})") in result_text)

    # 3. Use the dataset: every panel refreshes for it.
    await cdp.js("document.querySelector('#ingest-use').click()")
    await cdp.wait_for(f"!{VIS}('#ingest-modal')", "modal closed")
    status, ov1 = http_json("GET", f"{api}/analytics/eda/overview?dataset_id={ds1}")
    want = await cdp.js(f"money({ov1['data']['total_revenue']})")
    await cdp.wait_for(f"{TEXT}('#kpi-revenue') === {json.dumps(want)}", "KPI revenue for dataset 1")
    checks.ok("KPI revenue equals the API value", True, want)
    checks.ok("banner hidden once a dataset is selected", not await cdp.js(f"{VIS}('#no-dataset-banner')"))
    checks.ok("selection stored in localStorage",
              await cdp.js("localStorage.getItem('sri.selectedDatasetId')") == ds1)

    # 4. Audit tab: raw / validated / cleaned / warehouse, rejections, verification.
    await cdp.js("document.querySelector('#tab-audit').click()")
    await cdp.wait_for(f"{VIS}('#audit-content')", "audit content")
    await cdp.wait_for("document.querySelectorAll('#tbody-audit-stages tr').length > 0", "audit stage table")
    stage_cells = await cdp.js("Array.from(document.querySelector('#tbody-audit-stages tr').children).length")
    checks.ok("before/after table has metric + 4 stage columns", stage_cells == 5, f"{stage_cells} cells")
    raw_kpi = await cdp.js(f"{TEXT}('#audit-kpi-raw')")
    checks.ok("audit 'records read' matches manifest", raw_kpi == await cdp.js(f"num({counts['records_read']})"), raw_kpi)
    rej_text = await cdp.js(f"{TEXT}('#tbody-audit-rejections')")
    checks.ok("invalid-date rejection listed", "Invalid invoice date" in rej_text)
    verif = await cdp.js("Array.from(document.querySelectorAll('#tbody-audit-verification tr')).map(r => r.textContent)")
    checks.ok("verification checks rendered", len(verif) == len(audit1["manifest"]["verification"]) > 0, f"{len(verif)} checks")
    await cdp.js("document.querySelector('#tab-eda').click()")

    # 5. Escaping of file-provided values (description, extra header, display name).
    for tab in ("#tab-basket", "#tab-rfm", "#tab-eda"):
        await cdp.js(f"document.querySelector('{tab}').click()")
        await asyncio.sleep(0.7)
    executed = await cdp.js("[window.__xss, window.__xss2, window.__xss3].filter(Boolean).length")
    injected = await cdp.js("document.querySelectorAll('img[src=\"x\"]').length")
    checks.ok("HTML from the file / display name is not executed", executed == 0 and injected == 0,
              f"{executed} handlers ran, {injected} injected <img>")
    columns_text = await cdp.js(f"{TEXT}('#tbody-audit-columns')") or ""
    checks.ok("HTML column header shown as literal text in the audit", XSS_HEADER in columns_text)
    body_text = await cdp.js("document.body.textContent")
    checks.ok("HTML description shown as literal text", XSS_DESCRIPTION in body_text)

    # 6. Selection survives a reload.
    await cdp.reload()
    await ui_ready()
    await cdp.wait_for(f"{TEXT}('#kpi-revenue') === {json.dumps(want)}", "KPI revenue after reload")
    checks.ok("selection survives page reload", await cdp.js("document.querySelector('#dataset-select').value") == ds1)

    # 7. Second dataset (API) + switching refreshes the panels.
    status, staged = http_json("POST", f"{api}/datasets/uploads?filename=second.csv",
                               retail_csv("Spain", 40, 3.0, 5000).encode(), "text/csv")
    ds2 = staged["dataset"]["dataset_id"]
    status, job = http_json("POST", f"{api}/datasets/{ds2}/ingest",
                            json.dumps({"mapping": staged["inspection"]["mapping"]["suggested"]}).encode())
    while job["status"] not in ("succeeded", "failed", "cancelled"):
        time.sleep(0.2)
        _, job = http_json("GET", f"{api}/jobs/{job['job_id']}")
    checks.ok("second dataset loaded via API", job["status"] == "succeeded")
    await cdp.js("loadDatasets()")
    await cdp.js(f"(() => {{ const s = document.querySelector('#dataset-select'); s.value = {json.dumps(ds2)}; "
                 "s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    _, ov2 = http_json("GET", f"{api}/analytics/eda/overview?dataset_id={ds2}")
    want2 = await cdp.js(f"money({ov2['data']['total_revenue']})")
    await cdp.wait_for(f"{TEXT}('#kpi-revenue') === {json.dumps(want2)}", "KPI revenue for dataset 2")
    checks.ok("switching datasets refreshes KPIs", want2 != want, f"{want} -> {want2}")
    await cdp.js("document.querySelector('#tab-audit').click()")
    _, audit2 = http_json("GET", f"{api}/datasets/{ds2}/audit")
    raw2 = await cdp.js(f"num({audit2['manifest']['counts']['records_read']})")
    await cdp.wait_for(f"({TEXT}('#audit-dataset-name') || '').startsWith('second.csv') && "
                       f"{TEXT}('#audit-kpi-raw') === {json.dumps(raw2)}", "audit for dataset 2")
    checks.ok("audit tab follows the switch", True, f"records read {raw2}")
    await cdp.js("document.querySelector('#tab-olap').click()")
    await asyncio.sleep(2.0)
    checks.ok("OLAP tab opens without exceptions", not cdp.exceptions)
    await cdp.js("document.querySelector('#tab-eda').click()")

    # 8. Upload cancellation on a throttled connection leaves nothing behind.
    big = work / "big_upload.csv"
    with open(big, "w", encoding="utf-8") as fh:
        fh.write(retail_csv("EIRE", 1, 1.0).splitlines()[0] + "\n")
        row = "900001,0042A,ZERO-PREFIXED SKU,1,2011-03-01 10:00:00,1.25,13001,EIRE,x\n"
        fh.write(row * (8_000_000 // len(row)))
    _, before = http_json("GET", f"{api}/datasets")
    await cdp.send("Network.emulateNetworkConditions", offline=False, latency=0,
                   downloadThroughput=-1, uploadThroughput=256 * 1024)
    await cdp.js("document.querySelector('#btn-upload').click()")
    await cdp.wait_for(f"{VIS}('#ingest-modal')", "upload modal (cancel test)")
    await cdp.set_file("#ingest-file", big)
    await cdp.wait_for("!document.querySelector('#ingest-upload-btn').disabled", "big file accepted")
    await cdp.js("document.querySelector('#ingest-upload-btn').click()")
    await cdp.wait_for(f"/Uploading… [0-9.]+ [KM]B of/.test({TEXT}('#ingest-upload-status'))", "upload progress")
    receiving = False
    for _ in range(100):  # the server streams the body into .incoming/<token>.part while it arrives
        if list((datasets_dir / ".incoming").glob("*.part")):
            receiving = True
            break
        await asyncio.sleep(0.05)
    progress_text = await cdp.js(f"{TEXT}('#ingest-upload-status')")
    checks.ok("server was streaming the upload to a partial file before cancel", receiving)
    await cdp.js("document.querySelector('#ingest-upload-cancel').click()")
    await cdp.wait_for(f"({TEXT}('#ingest-upload-status') || '').startsWith('Upload cancelled')", "cancelled status")
    await cdp.send("Network.emulateNetworkConditions", offline=False, latency=0, downloadThroughput=-1, uploadThroughput=-1)
    leftovers = []
    for _ in range(50):
        leftovers = list((datasets_dir / ".incoming").glob("*.part"))
        if not leftovers:
            break
        await asyncio.sleep(0.2)
    _, after = http_json("GET", f"{api}/datasets")
    checks.ok("cancelled upload: progress was reported", True, progress_text)
    checks.ok("cancelled upload registers nothing", after["total"] == before["total"])
    checks.ok("cancelled upload leaves no partial file", not leftovers, f"{len(leftovers)} .part files")
    await cdp.js("closeIngestModal()")

    # 9. Delete the selected dataset through the UI (confirm dialog accepted).
    await cdp.js("document.querySelector('#btn-remove-dataset').click()")
    await cdp.wait_for(f"{TEXT}('#status-text') === 'Dataset deleted'", "delete finished")
    _, listing = http_json("GET", f"{api}/datasets")
    checks.ok("delete removes the dataset", ds2 not in [d["dataset_id"] for d in listing["datasets"]])
    checks.ok("delete asked for confirmation", any("Delete" in d for d in cdp.dialogs))
    checks.ok("no-dataset state after deleting the selection", await cdp.js(f"{VIS}('#no-dataset-banner')"))
    checks.ok("dataset folder removed", not (datasets_dir / ds2).exists())

    # 10. Bundled sample through the UI (779k rows).
    if run_sample:
        await cdp.wait_for("!document.querySelector('#no-dataset-banner [data-action=\"load-sample\"]').hidden",
                           "sample offer")
        started = time.time()
        await cdp.js("document.querySelector('#no-dataset-banner [data-action=\"load-sample\"]').click()")
        await cdp.wait_for(f"{VIS}('section.ingest-step[data-step=\"map\"]')", "sample mapping step", 120)
        await cdp.js("document.querySelector('#ingest-start').click()")
        await cdp.wait_for(f"{VIS}('section.ingest-step[data-step=\"done\"]')", "sample load results", 600)
        elapsed = time.time() - started
        await cdp.js("document.querySelector('#ingest-use').click()")
        await cdp.wait_for(f"{TEXT}('#kpi-revenue') === money(17374804.27)", "benchmark revenue KPI", 180)
        checks.ok("bundled sample loads through the UI with £17,374,804.27", True, f"{elapsed:.0f}s to results")
        orders = await cdp.js(f"{TEXT}('#kpi-orders')")
        checks.ok("benchmark invoices KPI", orders == await cdp.js("num(36969)"), orders)

    checks.ok("no uncaught JavaScript exceptions", not cdp.exceptions, "; ".join(cdp.exceptions)[:500])


async def run(args) -> int:
    browser = find_browser(args.browser)
    root = Path(tempfile.mkdtemp(prefix="sri_ui_"))
    datasets_dir = root / "datasets"
    env = dict(os.environ)
    env.update({
        "DATASETS_DIR": str(datasets_dir), "REGISTRY_DB_PATH": str(root / "registry.sqlite3"),
        "DATA_RAW_DIR": str(root / "raw"), "DATA_PROCESSED_DIR": str(root / "processed"),
        "OUTPUTS_DIR": str(root / "outputs"), "PROFILING_DIR": str(root / "outputs" / "profiling"),
        "PREPROCESSING_DIR": str(root / "outputs" / "preprocessing"), "ENABLE_CLOUD_EXPORT": "false",
        "SUPABASE_URL": "", "SUPABASE_KEY": "", "SUPABASE_SERVICE_ROLE_KEY": "",
    })
    port, dport = free_port(), free_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "src.app.main:app", "--host", "127.0.0.1",
                               "--port", str(port), "--log-level", "warning"], cwd=REPO, env=env)
    profile = root / "browser-profile"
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
        else:
            raise RuntimeError("API did not start")
        chrome = subprocess.Popen([browser, "--headless=new", f"--remote-debugging-port={dport}",
                                   f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                                   "--disable-extensions", "--window-size=1440,1000", "about:blank"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        if not targets:
            raise RuntimeError("Browser DevTools endpoint did not come up")
        print(f"browser: {browser}\napi: {base}\n")
        async with websockets.connect(targets[0]["webSocketDebuggerUrl"], max_size=64 * 1024 * 1024) as ws:
            cdp = CDP(ws)
            await cdp.start()
            try:
                await scenario(cdp, base, root, checks, not args.skip_sample, datasets_dir)
            except AssertionError as err:
                checks.ok("scenario completed", False, str(err))
            finally:
                if cdp.console_errors:
                    print("\nconsole errors (informational):")
                    for e in cdp.console_errors[:20]:
                        print("  -", e[:300])
                if cdp.exceptions:
                    print("\nuncaught exceptions:")
                    for e in cdp.exceptions[:20]:
                        print("  -", e[:500])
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
            shutil.rmtree(root, onerror=_force_remove)  # raw uploads are stored read-only
    failed = [r for r in checks.results if not r[1]]
    print(f"\n{len(checks.results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--browser", help="Path to chrome/msedge executable")
    parser.add_argument("--skip-sample", action="store_true", help="Skip the 779k-row bundled sample load")
    parser.add_argument("--keep", action="store_true", help="Keep the temporary data directory")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
