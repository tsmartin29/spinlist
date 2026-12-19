// Drives headless Chrome over the DevTools protocol for the i18n screen tests (node i18n_cdp.js jobs.json out.json).
// jobs.json: {chrome, jobs: [{name, base, lang, scenarios: [{name, js, settle_ms}]}]}. For each scenario: a fresh page of `base` (?lang= given),
// then the scenario's JS (an async function body), then every visible string of the page (text nodes, title/placeholder/aria-label/alt, option
// labels, plus any prompt/confirm/alert text) is written to out.json as {job: {scenario: [strings]}}.
const fs = require("fs"), cp = require("child_process"), http = require("http"), os = require("os"), path = require("path");
const { chrome, jobs } = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const getJson = (u, method = "GET") => new Promise((res, rej) => { const q = http.request(u, { method }, r => { let d = ""; r.on("data", c => d += c); r.on("end", () => { try { res(JSON.parse(d)); } catch (e) { rej(e); } }); }); q.on("error", rej); q.end(); });

const COLLECT = `(() => {
  const out = [], add = s => { s = String(s == null ? "" : s).replace(/\\s+/g, " ").trim(); if (s) out.push(s); };
  const skip = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"]);
  const walk = n => {
    if (n.nodeType === 3) { add(n.nodeValue); return; }
    if (n.nodeType !== 1 || skip.has(n.tagName)) return;
    for (const a of ["title", "placeholder", "aria-label", "alt"]) if (n.hasAttribute(a)) add("[" + a + "] " + n.getAttribute(a));
    if (n.tagName === "INPUT" && (n.type === "button" || n.type === "submit")) add("[value] " + n.value);
    for (const c of n.childNodes) walk(c);
    if (n.shadowRoot) for (const c of n.shadowRoot.childNodes) walk(c);
  };
  walk(document.documentElement);
  add("[doc-title] " + document.title);
  for (const d of (window.__dlg || [])) add("[" + d[0] + "] " + d.slice(1).join(" | "));
  return out;
})()`;

// collect until two reads in a row agree (late async parts of the page - Serato card, key-order tooltip, counts - have landed)
async function stable(ev, sleep, max = 14) {
  let prev = JSON.stringify(await ev(COLLECT));
  for (let i = 0; i < max; i++) { await sleep(350); const cur = JSON.stringify(await ev(COLLECT)); if (cur === prev) return JSON.parse(cur); prev = cur; }
  return JSON.parse(prev);
}

async function main() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sl_chrome_"));
  const port = 9300 + Math.floor(Math.random() * 400);
  const proc = cp.spawn(chrome, ["--headless=new", "--remote-debugging-port=" + port, "--user-data-dir=" + dir, "--no-first-run", "--disable-gpu", "--window-size=1500,950", "--disable-background-timer-throttling", "about:blank"], { stdio: "ignore" });
  const result = {};
  try {
    for (let i = 0; i < 60; i++) { try { await getJson(`http://127.0.0.1:${port}/json/version`); break; } catch (e) { await sleep(250); } }
    await Promise.all(jobs.map(async job => {          // the jobs (head/English, working tree/English, working tree/Spanish) run side by side in separate tabs
      result[job.name] = {};
      for (const sc of job.scenarios) {
        const tgt = await getJson(`http://127.0.0.1:${port}/json/new?about:blank`, "PUT");
        const ws = new WebSocket(tgt.webSocketDebuggerUrl);
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
        let id = 0; const pend = new Map();
        ws.onmessage = ev => { const m = JSON.parse(ev.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
        const send = (method, params = {}) => new Promise(res => { const n = ++id; pend.set(n, res); ws.send(JSON.stringify({ id: n, method, params })); });
        const ev = async (expr) => { const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result && r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails.exception || r.result.exceptionDetails).slice(0, 400)); return r.result.result.value; };
        try {
          await send("Page.enable"); await send("Runtime.enable");
          await send("Emulation.setDeviceMetricsOverride", { width: 1500, height: 950, deviceScaleFactor: 1, mobile: false });
          await send("Page.navigate", { url: job.base + "static/favicon.png" }); await sleep(200);
          await ev("localStorage.clear(); sessionStorage.clear(); 1");
          await send("Page.navigate", { url: job.base + (job.lang ? "?lang=" + job.lang : "") });
          let ready = false;
          for (let k = 0; k < 80 && !ready; k++) { await sleep(150); try { ready = await ev("document.readyState === 'complete' && typeof S !== 'undefined' && !!S.version"); } catch (e) { } }
          if (!ready) throw new Error("app did not load");
          await stable(ev, sleep);
          await ev("window.__dlg = []; window.prompt = (m, d) => { __dlg.push(['prompt', m, d]); return null; }; window.confirm = m => { __dlg.push(['confirm', m]); return false; }; window.alert = m => { __dlg.push(['alert', m]); }; 1");
          let err = null;
          if (sc.js) { try { await ev("(async () => {" + sc.js + "\n})()"); } catch (e) { err = String(e.message || e); } }
          await sleep(sc.settle_ms || 250);
          const strings = await stable(ev, sleep);
          result[job.name][sc.name] = err ? ["[scenario error] " + err.replace(/,?"objectId":"[^"]*"/g, "")].concat(strings) : strings;
        } catch (e) { result[job.name][sc.name] = ["[harness error] " + String(e.message || e)]; }
        try { ws.close(); await getJson(`http://127.0.0.1:${port}/json/close/${tgt.id}`); } catch (e) { }
      }
    }));
  } finally { try { proc.kill(); } catch (e) { } try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) { } }
  fs.writeFileSync(process.argv[3], JSON.stringify(result));
}
main().catch(e => { console.error(e); process.exit(1); });
